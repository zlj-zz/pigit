"""
Module: pigit/app.py
Description: Git TUI panels and application entry.
Author: Zev
Date: 2026-04-17
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from collections.abc import Callable, Iterator
from typing import NamedTuple, TypeVar

T = TypeVar("T")

from pigit.termui import (
    EventType,
    EVT_GOTO,
    EVT_SELECTION_CHANGED,
    FeedbackKind,
    bind_action,
    Application,
    Component,
    ComponentRoot,
    dismiss_sheet,
    ExitEventLoop,
    get_renderer,
    get_toast_signal,
    hide_spinner,
    keys,
    AsyncTask,
    pending_count,
    request_render,
    shutdown_pending_tasks,
    resolve_presentation_leaf,
    run_async,
    Segment,
    show_badge,
    show_sheet,
    show_spinner,
    show_toast,
    ToastPosition,
    set_theme,
)
from pigit.termui.cli_output import Console
from pigit.termui.containers import Column, SplitPane, TabView, ExclusiveView
from pigit.termui.tty_io import terminal_size
from pigit.termui.widgets import (
    AlertDialog,
    BindingBrowser,
    CommandPalette,
    Header,
    InputLine,
    PaletteItem,
    Popup,
    RepoSlot,
    TabSlot,
)
from pigit.termui.bindings import (
    ExecutableBinding,
    merge_footer_pairs,
    resolve_action_keys,
)
from pigit.termui.reactive import Signal
from pigit.termui.mouse import MouseEvent
from pigit.termui.types import LayerKind
from .app_header_state import HeaderState
from .app_merge_state import MergeStateStore
from .app_observe import ObserveDeps, ObserveHost
from .app_panel_nav import PanelNavigator
from .app_network_git import NetworkGit, NetworkGitOutcome
from .app_merge_workflow import MergeStepOutcome, MergeWorkflow
from .app_sequencer import SequencerControl
from .git.api import GitApi
from .git.model import ReflogEntry
from .ext.utils import copy_to_clipboard, relative_time, resolve_nerd_icons
from .app_branch import BranchPanel
from .app_footer import AppFooter
from .app_commit import CommitPanel
from .app_graph_panel import ContributionPanel
from .app_diff import DiffType, DiffViewer
from .app_inspector import InspectorSheet
from .app_types import InspectorHost, InspectorSnapshot
from .app_diff_preview import PreviewPanel
from .app_log_graph_preview import LogGraphPreview
from .app_stash import StashPanel
from .app_status import StatusPanel
from .app_workspace import WorkspacePanel
from .app_theme import THEME, report_nonerror, sheet_core
from .git.managed_repos import ManagedRepos
from .observe.overlay import should_defer_repo_refresh
from .app_bisect import guard_worktree_busy
from .repo_session import RepoSession
from .session_history import (
    HistoryRecord,
    SessionHistory,
    push_rewind,
    rewind_head,
)
from .config_data import AppConfig
from .workspace import WorkspaceSnapshots, first_usable_repo, load_diff
from .workspace_config import WorkspaceConfig

#: Path name appended to a workspace root whose members are all unusable.
#: ``confirm_repo("")`` falls back to the current directory, so an empty string
#: cannot mean "bind nothing" — this path never is a repository, so it does.
_EMPTY_WORKSPACE_SENTINEL = ".pigit-workspace-empty"

# Chrome heights in rows. The layout heights (build_root) and the
# top_chrome_pad / bottom_chrome_pad (setup_root) derive from these
# constants, so growing the chrome can never silently overlap toasts
# or sheets.
HEADER_HEIGHT = 2
FOOTER_HEIGHT = 2

# Universal actions that earn a permanent footer slot. Deliberately a short
# list rather than "every universal binding with a tip": the tab jumps,
# bisect, recent, push, pull and welcome all carry tips and would crowd out
# the panel hints the footer exists to show.
#
# Help earns its slot for a different reason than the other two: it is the
# entry point to every binding that is not on screen, so without it those
# tips are only discoverable by someone who already knows to press `?`.
FOOTER_ACTIONS = ("universal.inspector", "universal.help", "universal.quit")

# Same wording as handlers.repo_picker.EMPTY_MANAGED_REPOS_MSG so the same
# condition reads the same from the CLI and the TUI. Spelled out rather than
# imported: handlers is the CLI layer, and the app does not depend on it.
NO_MANAGED_REPOS_MSG = "No managed repos; use `pigit repo add`."

_logger = logging.getLogger(__name__)

#: Group title for the app's own actions, in Help and in the palette.
_GLOBAL_GROUP_TITLE = "Global"


def action_group_title(owner: Component) -> str:
    """Title for *owner*'s group of actions in Help and in the palette."""
    title_fn = getattr(owner, "get_help_title", None)
    return str(title_fn()) if callable(title_fn) else type(owner).__name__


class _SwitchResult(NamedTuple):
    """Outcome of a background RepoSession.build for repo switch."""

    ok: bool
    session: RepoSession | None = None
    error: str = ""


class PigitApplication(Application):
    """Pigit TUI application entry."""

    keymap_namespace = "universal"
    min_terminal_size: tuple[int, int] = (65, 10)

    #: Side preview starts here: the master floor plus a 70-column diff, which
    #: is the narrowest one still worth reading.
    LARGE_SCREEN_COLS = 130
    #: The list holds 60 columns where the preview appears and gains one for
    #: every five the terminal gains after 150, so the diff keeps the bulk of
    #: the growth. Capped at 120, past which only the diff grows.
    SIDE_PREVIEW_MASTER_MIN = 60
    SIDE_PREVIEW_MASTER_MAX = 120
    SIDE_PREVIEW_MASTER_STEADY_COLS = 150
    SIDE_PREVIEW_MASTER_GROWTH = 0.2

    @classmethod
    def side_preview_master_width(cls, cols: int) -> int:
        """Columns the list keeps while the side preview is up.

        A share of the width was the wrong shape here: tapering the ratio as
        the terminal grows stops the list growing -- it sat at 75 columns from
        250 to 300 -- because the ratio falls faster than the width rises.
        Counting columns per column instead keeps it rising and says what the
        layout actually wants: the list is as wide as its rows need, the diff
        takes the rest.
        """
        extra = max(0, cols - cls.SIDE_PREVIEW_MASTER_STEADY_COLS)
        return cls.SIDE_PREVIEW_MASTER_MIN + int(extra * cls.SIDE_PREVIEW_MASTER_GROWTH)

    # Body tree — assigned in build_root; required for a live TUI session.
    _tab_view: TabView
    _split_pane: SplitPane
    _body_view: ExclusiveView
    _palette: CommandPalette
    _status_panel: StatusPanel
    _stash_panel: StashPanel
    _branch_panel: BranchPanel
    _commit_panel: CommitPanel
    _graph_panel: ContributionPanel
    _diff_panel: DiffViewer
    _panel_nav: PanelNavigator
    #: ``None`` outside workspace mode; the overview page is tab 6 there.
    _workspace_panel: WorkspacePanel | None = None

    def __init__(
        self,
        *,
        git_api: GitApi | None = None,
        managed_repos: ManagedRepos | None = None,
        config: AppConfig,
        workspace: WorkspaceConfig | None = None,
    ) -> None:
        super().__init__(input_takeover=True)
        set_theme(THEME)
        self._git_api = git_api or GitApi()
        self._managed_repos = managed_repos
        #: Workspace mode: member repos replace the cwd as the repo source.
        self._workspace = workspace
        self._snapshots = (
            WorkspaceSnapshots(workspace, self._git_api.executor)
            if workspace is not None
            else None
        )
        # Undo stack must exist before RepoSession.build (Status/Branch VMs).
        self._session_history = SessionHistory(max_items=100, max_memory_mb=50)
        self._session = RepoSession.build(
            self._git_api,
            self._initial_repo_path(),
            self._session_history,
            commit_log_limit=config.commit_log_limit,
        )
        # Aliases keep existing lambdas (get_git=lambda: self._git, …) working.
        self._git = self._session.git
        self._repo_path = self._session.repo_path
        self._repo_name = self._session.repo_name
        self._status_vm = self._session.status_vm
        self._commit_vm = self._session.commit_vm
        self._branch_vm = self._session.branch_vm
        self._palette_vm_unsubs: list[Callable[[], None]] = []
        self._repo_token: object = object()
        # True while a RepoSession.build for a switch is in flight (spinner on).
        self._switch_in_flight = False
        self._session_history.attach_repo(self._session.repo_path)
        self._bind_session_vm_tokens(self._session)
        # Header state
        self._header_state = HeaderState(THEME)
        self._branch_signal: Signal[str] = self._header_state.branch_signal
        self._header_unsub = self._header_state.bind_to_bus(self._event_bus)
        self._toast_unsub = get_toast_signal().subscribe(self._on_toast_shown)
        self._merge_state_store = MergeStateStore(
            self._header_state,
            get_git_dir=self._git.get_git_dir,
        )
        self._alert_dialog = AlertDialog(on_result=lambda _: None)
        self._add_worktree_input = InputLine(
            prompt="Add worktree (path [branch], quote paths with spaces): ",
            on_submit=self._on_add_worktree_submit,
            on_cancel=dismiss_sheet,
            allow_newline=False,
        )
        self._bisect_start_input = InputLine(
            prompt="Start bisect (good [bad]; bad defaults to HEAD): ",
            on_submit=self._on_bisect_start_submit,
            on_cancel=dismiss_sheet,
            allow_newline=False,
        )
        self._config = config
        self._observe_host: ObserveHost | None = None
        self._header_reload_token: object | None = None
        # Inspector async-load state
        self._inspector_task: AsyncTask | None = None
        self._inspector_token: object = None
        # Background push/pull (must not use exec_external on the worker)
        self._network_sync_task: AsyncTask[NetworkGitOutcome] = AsyncTask()
        self._merge_task: AsyncTask[MergeStepOutcome] = AsyncTask()
        self._network_git = NetworkGit(
            store=self._merge_state_store,
            get_git=lambda: self._git,
            navigate_product=self.navigate_product,
            get_sync_task=lambda: self._network_sync_task,
            get_refresh_git_vms=lambda: self._refresh_git_vms(),
            get_schedule_reload_header=lambda: self._schedule_reload_header(),
            get_alert_dialog=lambda: self._alert_dialog,
            get_worktree_gate=lambda: self._session.worktree_gate,
            guard_async=self._guard_repo_async,
        )
        self._merge_workflow = MergeWorkflow(
            store=self._merge_state_store,
            network=self._network_git,
            get_git=lambda: self._git,
            navigate_product=self.navigate_product,
            get_branch_panel=lambda: self._branch_panel,
            get_alert_dialog=lambda: self._alert_dialog,
            get_refresh_git_vms=lambda: self._refresh_git_vms(),
            get_schedule_reload_header=lambda: self._schedule_reload_header(),
            get_record_rewind=lambda: self._record_rewind,
            get_worktree_gate=lambda: self._session.worktree_gate,
            get_merge_task=lambda: self._merge_task,
        )
        self._sequencer = SequencerControl(
            get_git=lambda: self._git,
            get_repo_path=lambda: self._repo_path,
            navigate_product=self.navigate_product,
            get_alert_dialog=lambda: self._alert_dialog,
            get_refresh_git_vms=lambda: self._refresh_git_vms(),
            get_refresh_active_panel=lambda: self._refresh_active_panel(),
            get_record_rewind=lambda: self._record_rewind,
            get_worktree_busy=lambda: self._session.worktree_gate.busy,
        )
        # Adaptive split state
        self._preview_panel: PreviewPanel | None = None
        self._log_graph_preview: LogGraphPreview | None = None
        self._is_large_screen = False
        self._diff_preview_wanted = config.diff_preview_default
        self._log_graph_wanted = config.log_graph_default
        self._preview_unsub: Callable[[], None] | None = None

    def _initial_repo_path(self) -> str | None:
        """Path the first session opens.

        Returns:
            The workspace's first usable repository, ``None`` to discover from
            the current directory (single-repo mode), or a sentinel path that
            cannot be a repository when no member is usable — which leaves the
            session unbound so :meth:`run` can explain what to fix.
        """
        if self._workspace is None:
            return None
        usable = first_usable_repo(self._workspace, self._git_api)
        if usable:
            return usable
        return os.path.join(self._workspace.root, _EMPTY_WORKSPACE_SENTINEL)

    @property
    def _workspace_switcher_repos(self) -> dict[str, dict]:
        """Switcher rows for the workspace, before any git probe has run."""
        if self._workspace is None:
            return {}
        return {
            repo.name: {"path": repo.path, "meta": {}}
            for repo in self._workspace.repos
        }

    def build_root(self) -> Component:
        footer = AppFooter(theme=THEME, id="footer")
        footer.set_global_help(self._global_footer_entries())

        # Side previews are created at app level but only inserted into the
        # layout on large screens: Status/Stash use diff preview, Branch uses
        # the log-graph preview. At most one is in the split pane at a time.
        # VMs come from self._session (aliases set in __init__).
        self._preview_panel = PreviewPanel(
            id="preview",
            status_vm=self._status_vm,
            guard_async=self._guard_repo_async,
            source_loader=self._load_diff_source,
            get_repo_path=lambda: self._repo_path,
            workspace_loader=self._workspace_diff_loader,
        )
        self._log_graph_preview = LogGraphPreview(
            id="log_graph_preview",
            vm=self._branch_vm,
            guard_async=self._guard_repo_async,
        )

        self._status_panel = StatusPanel(
            vm=self._status_vm,
            id="status",
            default_view=self._config.status_view,
            on_toggle_preview=self.toggle_side_preview,
            nerd_icons=resolve_nerd_icons(self._config.icons),
        )
        self._stash_panel = StashPanel(
            vm=self._status_vm,
            id="stash",
            on_toggle_preview=self.toggle_side_preview,
        )
        status_panel = self._status_panel
        stash_panel = self._stash_panel

        self._branch_panel = BranchPanel(
            vm=self._branch_vm,
            branch_signal=self._branch_signal,
            id="branch",
            on_toggle_preview=self.toggle_side_preview,
            get_git=lambda: self._git,
        )
        branch_panel = self._branch_panel

        self._commit_panel = CommitPanel(
            vm=self._commit_vm,
            id="commit",
        )
        commit_panel = self._commit_panel
        self._graph_panel = ContributionPanel(
            vm=self._commit_vm,
            id="graph",
        )
        graph_panel = self._graph_panel
        self._diff_panel = DiffViewer(
            id="diff",
            word_diff=self._config.word_diff,
            guard_async=self._guard_repo_async,
            on_file_picker=self.open_diff_file_picker,
            source_loader=self._load_diff_source,
        )
        tabs: list[Component] = [
            status_panel,
            stash_panel,
            branch_panel,
            commit_panel,
            graph_panel,
        ]
        if self._workspace is not None and self._snapshots is not None:
            self._workspace_panel = WorkspacePanel(
                snapshots=self._snapshots,
                config=self._config,
                get_focus_path=lambda: self._repo_path,
                on_open=self._switch_repo,
                refresh_sec=self._workspace.refresh_sec,
                get_loop=lambda: self._loop,
                id="workspace",
            )
            tabs.append(self._workspace_panel)

        self._tab_view = TabView(
            children=tabs,
            start="status",
            on_switch=self._on_tab_switch,
            id="tab_view",
        )
        tab_view = self._tab_view

        cols, _ = terminal_size()
        self._is_large_screen = cols >= self.LARGE_SCREEN_COLS

        self._split_pane = SplitPane(
            master=tab_view,
            breakpoint_cols=self.LARGE_SCREEN_COLS,
            master_width=self.side_preview_master_width,
            min_master=self.SIDE_PREVIEW_MASTER_MIN,
            max_master=self.SIDE_PREVIEW_MASTER_MAX,
            id="split_pane",
        )
        self._body_view = ExclusiveView(
            [self._split_pane, self._diff_panel],
            visible=self._split_pane,
            id="body",
        )

        # The catalog is rebuilt on every open (which actions are reachable
        # depends on what is on screen), so nothing is passed here.
        self._palette = CommandPalette(
            items=[],
            on_execute=self._on_palette_execute,
            on_dismiss=self._dismiss_palette,
            id="palette",
        )

        self._panel_nav = PanelNavigator(
            get_tab_view=lambda: tab_view,
            get_status_panel=lambda: status_panel,
            get_stash_panel=lambda: stash_panel,
            get_branch_panel=lambda: branch_panel,
            get_commit_panel=lambda: commit_panel,
            get_graph_panel=lambda: graph_panel,
            get_worktree_busy=lambda: self._session.worktree_gate.busy,
            get_workspace_panel=lambda: self._workspace_panel,
        )

        # Most-recent anchored picker popup. Kept for tests/inspection (asserts
        # on `.open` right after showing) and replaced on each open; closing is
        # handled by the Popup shell (esc / dismiss_on_miss), so this may hold a
        # closed instance between opens.
        self._panel_picker_popup: Popup | None = None
        self._tab_slot = TabSlot(
            tab_name=self._header_state.tab_signal,
            tab_key=self._header_state.tab_key_signal,
            # The total comes from the ring, not a literal: the counter tells
            # the reader the number keys run 1..N without a tab bar.
            tab_total=str(len(self._panel_nav.panel_ring())),
            on_open=self.open_panel_picker,
            id="tab_slot",
        )
        self._header = Header(
            left=self._header_state.left,
            right=self._header_state.right,
            left_child=RepoSlot(
                name=self._header_state.repo_signal,
                on_open=self.open_repo_switcher,
                fg=THEME.fg_header_repo,
                id="repo_slot",
            ),
            right_child=self._tab_slot,
            separator=True,
            sep_fg=THEME.fg_dim,
            id="header",
        )
        children = [
            self._header,
            self._body_view,
        ]
        heights: list = [HEADER_HEIGHT, "flex"]
        if self._config.show_footer:
            children.append(footer)
            heights.append(FOOTER_HEIGHT)

        self._observe_host = ObserveHost(
            ObserveDeps(
                get_git=lambda: self._git,
                get_repo_path=lambda: self._repo_path,
                get_config=lambda: self._config,
                get_status_vm=lambda: self._status_vm,
                get_tab_view=lambda: tab_view,
                get_status_panel=lambda: status_panel,
                get_stash_panel=lambda: stash_panel,
                get_preview_panel=lambda: self._preview_panel,
                get_detail_panel=lambda: (
                    self._diff_panel if self._is_detail_open() else None
                ),
                get_log_graph_preview=lambda: self._log_graph_preview,
                get_diff_preview_wanted=lambda: self._diff_preview_wanted,
                get_log_graph_wanted=lambda: self._log_graph_wanted,
                get_is_large_screen=lambda: self._is_large_screen,
                get_root=lambda: self._root,
                get_loop=lambda: self._loop,
                get_worktree_busy=lambda: self._session.worktree_gate.busy,
                schedule_reload_header=self._schedule_reload_header,
                refresh_header_dirty=self._refresh_header_dirty,
                refresh_list_panel=self._refresh_list_panel,
            )
        )
        return Column(children=children, heights=heights)

    def _on_tab_switch(self, panel: Component) -> None:
        """React to TabView switching to a new panel.

        Adjusts the adaptive layout on large screens and emits
        ``selection_changed`` so bus subscribers (footer, header, preview)
        can update themselves.
        """
        if self._is_large_screen:
            cols, _ = terminal_size()
            self._apply_body_widths(cols)
        panel.emit(EVT_SELECTION_CHANGED)
        if self._observe_host is not None:
            self._observe_host.on_tab_switch()

    def setup_root(self, root: ComponentRoot) -> None:
        # Header is always shown; footer only when show_footer. Sheets and toasts
        # stay within the body region between them.
        root.top_chrome_pad = HEADER_HEIGHT
        root.bottom_chrome_pad = FOOTER_HEIGHT if self._config.show_footer else 0
        self._help_browser = BindingBrowser(
            key_fg=THEME.fg_info,
            on_invoke_error=self._on_help_invoke_error,
        )
        self._help_browser.set_groups(self.get_help_groups())
        self._help_popup = Popup(
            self._help_browser,
            exit_key=keys.KEY_ESC,
        )

    def _on_help_invoke_error(self, exc: BaseException) -> None:
        """Toast after Help dismiss when an invoked binding raises."""
        show_toast(str(exc) or "Action failed", duration=2.5, kind=FeedbackKind.ERROR)

    def _on_toast_shown(self, toast: tuple[str, FeedbackKind | None] | None) -> None:
        """Copy a failure to the clipboard; the toast itself is not durable.

        A toast lives three seconds, so an error the user was not looking at is
        gone before they can act on it -- and the message is exactly what they
        would paste into an issue. Non-error toasts are left alone.

        An empty message is skipped rather than copied: it would clear the
        clipboard, which is worse than leaving it stale. Those are reachable --
        the failure-toast sites format ``str(exc)``, which is ``""`` for a bare
        ``Exception()`` -- so the guard is load-bearing, not defensive.
        """
        if toast is None:
            return
        message, kind = toast
        if kind is FeedbackKind.ERROR and message:
            copy_to_clipboard(message)

    def get_help_groups(self) -> list[tuple[str, list[ExecutableBinding]]]:
        """Help for the active presentation panel, then Global app bindings.

        Both slices come from :meth:`binding_group`, the same function behind
        the palette's catalog, so a row's keys and description cannot be stated
        two ways. The selection differs on purpose: Help names the panel being
        presented, the palette follows focus -- which is the open overlay's
        leaf when there is one.
        """
        active = self._resolve_active_panel()
        candidates = [None if active is None else self.binding_group(active)]
        candidates.append(self.binding_group(self))
        return [group for group in candidates if group is not None]

    def binding_group(
        self, owner: Component
    ) -> tuple[str, list[ExecutableBinding]] | None:
        """The ``(title, rows)`` group for *owner*, or None if it declares none."""
        rows = owner.get_executable_bindings()
        if not rows:
            return None
        title = _GLOBAL_GROUP_TITLE if owner is self else action_group_title(owner)
        return (title, rows)

    def iter_action_owners(self) -> Iterator[Component]:
        """Yield the app, then the mounted components on the path to the focus leaf.

        Focus is the whole test, and it has to be. ``TabView`` cold-unmounts
        the panel you leave, so its list is still ``[]``: the action would
        quietly do nothing -- or, if the list were staler than empty, act on a
        cursor nobody can see. Every panel loads on the way in (``route_to``
        mounts it, then calls its ``refresh``), so a panel the user is *on* is
        a panel with content.
        """
        yield self
        node = self._focused_component()
        seen: set[int] = set()
        while node is not None:
            if id(node) in seen:
                _logger.warning("Cycle in the parent chain at %s", type(node).__name__)
                return
            seen.add(id(node))
            if node.is_mounted():
                yield node
            node = node.parent

    def _focused_component(self) -> Component | None:
        """Where the keyboard is: an open overlay's leaf, else the body's."""
        if self._root is None:
            return None
        return self._root._focus_manager.get_focus_leaf()

    def collect_binding_groups(self) -> list[tuple[str, list[ExecutableBinding]]]:
        """``(title, rows)`` for the app and the components the user is on.

        The catalog the palette filters, in the order it shows: Global first,
        then the focus path outward. Components that declare nothing are
        dropped, so this is exactly the set of groups with rows.
        """
        groups = [self.binding_group(owner) for owner in self.iter_action_owners()]
        return [group for group in groups if group is not None]

    def _open_help_browser(self) -> None:
        """Rebuild groups and show Help when the popup is closed."""
        popup = self._help_popup
        browser = self._help_browser
        if popup is None or browser is None:
            return
        browser.set_groups(self.get_help_groups())
        if not popup.open:
            popup.toggle()

    def after_start(self):
        cols, _ = terminal_size()
        if self._is_large_screen:
            self._apply_body_widths(cols)

        # Initialize header with repo info
        try:
            head = self._git.get_head() or ""
            self._repo_name = (
                os.path.basename(self._repo_path) if self._repo_path else ""
            )
            self._header_state.repo = self._repo_name
            self._header_state.branch = head
            self._schedule_reload_header()
        except Exception:
            logging.warning("Failed to initialize repo info", exc_info=True)
            show_toast(
                "Failed to load repo info. Check git configuration.",
                duration=3.0,
                position=ToastPosition.BOTTOM_LEFT,
                kind=FeedbackKind.ERROR,
            )

        self._merge_state_store.try_restore(self._git.is_merge_in_progress)
        if self._workspace_panel is not None:
            # A workspace starts on the list of its repositories, which is the
            # only page that shows more than the one repo the session opened.
            self._tab_view.route_to(self._workspace_panel.id)
        self._maybe_show_welcome_on_first_run()

        if self._config.repo_observe and self._observe_host is not None:
            self._start_observe_async()

        # Initial sync: all components are mounted now, so subscribers receive
        # the event and update header/footer/preview.
        if self._tab_view.visible is not None:
            self._on_tab_switch(self._tab_view.visible)

    def _start_observe_async(self) -> None:
        """Start repo observation off the first frame.

        The two git-dir probes run on a worker; the backend and loop timers
        attach on the UI thread (Signal subscription + ``add_interval`` are
        not worker-safe), then re-render so the observe state appears.
        """
        host = self._observe_host

        def done(ctx) -> None:
            if ctx is not None and not host._started:
                host.attach(ctx)
                request_render()

        AsyncTask().start(host.resolve_ctx, done)

    def _maybe_show_welcome_on_first_run(self) -> None:
        """Open Welcome Sheet once when :func:`should_auto_show_welcome` allows."""
        from .app_welcome import build_welcome_content, should_auto_show_welcome
        from .welcome_state import save_welcome_seen

        if self._root is None:
            return
        rows = build_welcome_content(self)
        if not should_auto_show_welcome(
            self._config,
            self._root,
            min_terminal_rows=self.min_terminal_size[1],
            content_rows=len(rows),
        ):
            return
        self._show_welcome(on_dismiss=save_welcome_seen, rows=rows)

    def _show_welcome(
        self,
        *,
        on_dismiss: Callable[[], None],
        rows: list | None = None,
    ) -> None:
        """Open Welcome Sheet with the given dismiss callback."""
        from .app_welcome import (
            WELCOME_SHEET_MAX_FRACTION,
            WelcomeSheet,
            build_welcome_content,
        )

        content = rows if rows is not None else build_welcome_content(self)
        sheet = WelcomeSheet(on_dismiss=on_dismiss, rows=content)
        show_sheet(
            sheet,
            edge="top",
            title_core=sheet_core("Welcome to Pigit"),
            max_fraction=WELCOME_SHEET_MAX_FRACTION,
            edge_fg=THEME.fg_accent,
        )

    # Deliberately keyless. The guide opens itself on first run
    # (``_maybe_show_welcome_on_first_run``); after that it is reached from the
    # Help panel (``?``), which lists every action including the keyless ones
    # and runs the selected row. A global shortcut would be one more key to
    # keep clear for a screen most people read once.
    @bind_action("show_welcome", desc="Show welcome guide", tip="Welcome")
    def show_welcome(self) -> None:
        """Open the onboarding Welcome sheet (no-op when another overlay is open)."""
        if self._root is None or self._root.has_overlay_open():
            return
        self._show_welcome(on_dismiss=lambda: None)

    def on_exit(self) -> None:
        """Stop repo observation and dispose the current repo session.

        ``observe.stop`` is best-effort cleanup; the session must always be
        disposed (ObserveHost holds a status_vm items subscription).
        """
        try:
            if self._observe_host is not None:
                self._observe_host.stop()
        finally:
            self._session.dispose()

    def _guard_repo(self, token: object, callback: Callable) -> Callable:
        """Drop async UI results when ``token`` no longer matches ``_repo_token``."""

        def guarded(result):
            if token is not self._repo_token:
                return None
            return callback(result)

        return guarded

    def _guard_repo_async(self, callback: Callable) -> Callable:
        """Capture the current repo token and wrap ``callback`` (non-VM loads)."""
        return self._guard_repo(self._repo_token, callback)

    def _bind_session_vm_tokens(self, session: RepoSession) -> None:
        """Stamp session VMs with the app's current ``_repo_token``."""
        for vm in (session.status_vm, session.commit_vm, session.branch_vm):
            vm.bind_repo_token(self._repo_token)

    def _bump_repo_token(self) -> object:
        """Advance the repo generation; invalidate in-flight loads on current VMs."""
        self._repo_token = object()
        self._bind_session_vm_tokens(self._session)
        return self._repo_token

    def _global_footer_entries(self) -> list[tuple[str, str]]:
        """Resolve the app's permanent footer hints from their bindings.

        Resolving the keys instead of hardcoding the letters means a remapped
        key shows what the user actually has to press; the previous literal
        ``[("I", "Inspector"), ("Q", "Quit")]`` also hid that ``q`` works.
        """
        wanted = set(FOOTER_ACTIONS)
        raw = [
            (key, binding.tip)
            for binding in self._action_bindings
            if binding.action in wanted and binding.tip is not None
            for key in resolve_action_keys(binding)
        ]
        return merge_footer_pairs(raw)

    def _can_switch(self) -> bool:
        """Block repo switch while network sync or a git sequencer is active."""
        from .app_bisect import guard_bisect_active, guard_sequencer_active

        if self._network_git.busy:
            show_toast(
                "Push/pull in progress…",
                duration=2.0,
                kind=FeedbackKind.ERROR,
            )
            return False
        # Abandoning a checkout/stash mid-rewrite to open another repo would
        # leave this one half-applied, so hold the switch until it finishes.
        if guard_worktree_busy(self._session.worktree_gate.busy):
            return False
        if guard_sequencer_active(self._git):
            return False
        if guard_bisect_active(self._git):
            return False
        return True

    def _close_overlays(self) -> None:
        """Close inspector, Diff detail, sheets, and Help before switching repos."""
        self._cancel_inspector_load()
        self._close_detail_if_open()
        dismiss_sheet()
        popup = getattr(self, "_help_popup", None)
        if popup is not None and popup.open:
            popup.toggle()

    def _switch_repo(self, path: str) -> None:
        """Build a new RepoSession for ``path`` and apply it on the UI thread."""
        if self._switch_in_flight:
            return
        if path and os.path.realpath(path) == os.path.realpath(self._repo_path or ""):
            # The overview opens on the repo the session already has; rebuilding
            # it would dispose the live session, drop every open sheet and lose
            # the panel state for no gain.
            self._tab_view.route_to("status")
            return
        if not self._can_switch():
            return
        self._close_overlays()
        token = self._bump_repo_token()
        self._switch_in_flight = True
        show_spinner("Switching repo…", position=ToastPosition.CENTER)

        def work() -> _SwitchResult:
            try:
                session = RepoSession.build(
                    self._git_api,
                    path,
                    self._session_history,
                    commit_log_limit=self._config.commit_log_limit,
                )
                if not session.repo_path:
                    session.dispose()
                    return _SwitchResult(False, error="Not a git repository")
                return _SwitchResult(True, session=session)
            except Exception as exc:
                return _SwitchResult(False, error=str(exc))

        AsyncTask().start(work, lambda result: self._switch_done(result, token))

    def _switch_done(self, result: _SwitchResult, token: object) -> None:
        """UI-thread switch completion: hide spinner; apply or toast."""
        self._switch_in_flight = False
        hide_spinner()
        if token is not self._repo_token:
            if result.ok and result.session is not None:
                result.session.dispose()
            return
        if not result.ok or result.session is None:
            show_toast(
                f"Switch failed: {result.error or 'unknown error'}",
                duration=3.0,
                kind=FeedbackKind.ERROR,
            )
            return
        self._apply_session(result.session)

    def _point_at(self, session: RepoSession) -> None:
        """Swap aliases and retarget panels/hosts at ``session`` (no dispose)."""
        self._git = session.git
        self._repo_path = session.repo_path
        self._repo_name = session.repo_name
        self._status_vm = session.status_vm
        self._commit_vm = session.commit_vm
        self._branch_vm = session.branch_vm
        self._bind_session_vm_tokens(session)
        self._retarget_panels(session)
        if self._observe_host is not None:
            self._observe_host.rebind_session()
        self._merge_state_store.rebind(session.git)
        self._header_state.repo = session.repo_name
        self._schedule_reload_header()

    def _apply_session(self, session: RepoSession) -> None:
        """Retarget panels and hosts; commit ``self._session`` only on full success."""
        old = self._session
        try:
            self._point_at(session)
            self._tab_view.route_to("status")
            self._session_history.attach_repo(session.repo_path)
        except Exception as exc:
            try:
                self._point_at(old)
            except Exception:
                logging.exception("Failed to restore panels after aborted switch")
            session.dispose()
            show_toast(
                f"Switch failed: {exc}",
                duration=3.0,
                kind=FeedbackKind.ERROR,
            )
            return
        self._session = session
        old.dispose()
        request_render()

    def _retarget_panels(self, session: RepoSession) -> None:
        """Point mounted panels at ``session`` ViewModels (no dispose)."""
        self._status_panel.set_vm(session.status_vm)
        self._stash_panel.set_vm(session.status_vm)
        self._branch_panel.set_vm(session.branch_vm)
        self._commit_panel.set_vm(session.commit_vm)
        self._graph_panel.set_vm(session.commit_vm)
        if self._preview_panel is not None:
            self._preview_panel.set_vm(session.status_vm)
        if self._log_graph_preview is not None:
            self._log_graph_preview.set_vm(session.branch_vm)

    def _start_repo_observe(self) -> None:
        """Delegate to ObserveHost.start()."""
        if self._observe_host is not None:
            self._observe_host.start()

    def _build_observe_roots(self):
        """Delegate to ObserveHost.build_roots()."""
        if self._observe_host is None:
            return []
        return self._observe_host.build_roots()

    def _resync_observe_roots(self, *, reset: bool = False) -> None:
        """Delegate to ObserveHost.resync_roots()."""
        if self._observe_host is not None:
            self._observe_host.resync_roots(reset=reset)

    def _stop_repo_observe(self) -> None:
        """Delegate to ObserveHost.stop()."""
        if self._observe_host is not None:
            self._observe_host.stop()

    def _on_observe_batch(self, batch) -> None:
        """Delegate to ObserveHost.on_batch()."""
        if self._observe_host is not None:
            self._observe_host.on_batch(batch)

    def _refresh_header_dirty(self) -> None:
        """Update just the worktree dirty dot from the observe digest.

        Worktree edits cannot change branch tracking, so skip the full header
        reload (two git subprocesses per batch) and reuse the digest the
        observe poll already computed. Called from on_batch for
        WORKTREE_META/INDEX/STASH kinds.
        """
        if self._observe_host is None:
            return
        observed = self._observe_host.worktree_dirty
        if observed is None:
            # Worktree observe not active on this tab; nothing fresh to read.
            return
        self._header_state.dirty = observed

    def _header_dirty_probe(self) -> bool:
        """Dirty flag from observe digest when active, else a direct probe.

        The observe host already runs ``git status --porcelain`` on every poll;
        reusing its last digest avoids a second git call per header refresh.
        """
        if self._observe_host is not None:
            observed = self._observe_host.worktree_dirty
            if observed is not None:
                return observed
        return self._git.is_worktree_dirty()

    def _schedule_reload_header(self) -> None:
        """Async-load branch/ahead/behind + dirty into HeaderState.

        The git probes run in the worker thread; ``apply`` only writes Signal
        state on the UI thread (never runs git).
        """
        token = object()
        self._header_reload_token = token

        def worker() -> tuple[str, int, int, bool]:
            head, ahead, behind = self._git.get_head_tracking()
            return head, ahead, behind, self._header_dirty_probe()

        def apply(result: tuple[str, int, int, bool]) -> None:
            if token is not self._header_reload_token:
                return
            branch, ahead, behind, dirty = result
            self._header_state.branch = branch
            self._header_state.ahead = ahead
            self._header_state.behind = behind
            self._header_state.dirty = dirty

        run_async(worker, apply)

    def _side_preview_for_active(self) -> Component | None:
        """Return the one large-screen side panel for the current tab, or None."""
        if self._is_detail_open() or not self._is_large_screen:
            return None
        active = resolve_presentation_leaf(self._tab_view.visible)
        if isinstance(active, (StatusPanel, StashPanel, WorkspacePanel)):
            return self._preview_panel if self._diff_preview_wanted else None
        if isinstance(active, BranchPanel):
            return self._log_graph_preview if self._log_graph_wanted else None
        return None

    def _apply_body_widths(self, cols: int) -> None:
        """Update SplitPane detail and widths for the active tab."""
        if self._is_detail_open():
            return
        active = resolve_presentation_leaf(self._tab_view.visible)
        if isinstance(active, (StatusPanel, StashPanel, WorkspacePanel)):
            self._split_pane.set_detail(self._preview_panel)
            self._split_pane.set_detail_wanted(
                self._is_large_screen and self._diff_preview_wanted
            )
        elif isinstance(active, BranchPanel):
            self._split_pane.set_detail(self._log_graph_preview)
            self._split_pane.set_detail_wanted(
                self._is_large_screen and self._log_graph_wanted
            )
        else:
            self._split_pane.set_detail(None)
            self._split_pane.set_detail_wanted(False)
        self._split_pane.apply_terminal_width(cols)

    @bind_action("help", "?", desc="Toggle this help panel", tip="Help")
    def toggle_help(self):
        """Toggle help popup visibility. Rebuild groups so Commit's title tracks log_ref."""
        popup = self._help_popup
        if popup is None:
            return
        if popup.open:
            popup.toggle()
            return
        self._open_help_browser()

    @bind_action("palette", ";", desc="Open command palette")
    def toggle_palette(self):
        """Toggle command palette visibility."""
        if self._root is None:
            return
        if self._palette.is_active:
            self._palette.close()
        else:
            from pigit.app_command_palette import with_parameterized
            from pigit.termui.widgets import list_slots_for_term

            # Same height source as Sheet.resolve_height (root size, not a
            # second terminal_size() read that can disagree after resize).
            term_h = self._root._size[1]
            if term_h <= 0:
                term_h = terminal_size()[1]
            slots = list_slots_for_term(term_h)
            self._palette.open(
                items=with_parameterized(
                    self.palette_catalog(),
                    branch_names=lambda: [b.name for b in self._branch_vm.items.value],
                    file_names=lambda: [
                        f.get_file_str() for f in self._status_vm.items.value
                    ],
                    reflog_entries=lambda: self._git.list_reflog(),
                ),
                list_slots=slots,
            )
            self._root.show_sheet(
                self._palette,
                title_core=sheet_core("Commands"),
                edge_fg=THEME.fg_accent,
            )
            # Branch/status lists may be empty until their panels mount; load
            # both and refresh arg candidates when the Signals update.
            self._branch_vm.refresh()
            self._status_vm.refresh()
            self._palette_vm_unsubs.append(
                self._branch_vm.items.subscribe(self._on_palette_vm_items_changed)
            )
            self._palette_vm_unsubs.append(
                self._status_vm.items.subscribe(self._on_palette_vm_items_changed)
            )

    @bind_action("goto_status", "1", desc="Switch to Status panel", tip="Status")
    def goto_status(self):
        """Switch focus to the Status panel."""
        self._close_detail_if_open()
        self._focus_destination(self._status_panel)

    @bind_action("goto_stash", "2", desc="Switch to Stash panel", tip="Stash")
    def goto_stash(self):
        """Switch focus to the Stash panel."""
        self._close_detail_if_open()
        self._focus_destination(self._stash_panel)

    @bind_action("goto_branch", "3", desc="Switch to Branch tab", tip="Branch")
    def goto_branch(self):
        """Switch focus to the Branch panel."""
        self._close_detail_if_open()
        self._focus_destination(self._branch_panel)

    @bind_action("goto_commit", "4", desc="Switch to Commit tab", tip="Commit")
    def goto_commit(self):
        """Switch focus to the Commit panel."""
        self._close_detail_if_open()
        self._focus_destination(self._commit_panel)

    @bind_action("goto_graph", "5", desc="Switch to Graph tab", tip="Graph")
    def goto_graph(self):
        """Switch focus to the contribution graph panel."""
        self._close_detail_if_open()
        self._focus_destination(self._graph_panel)

    @bind_action(
        "goto_workspace", "6", desc="Switch to the workspace overview (workspaces only)"
    )
    def goto_workspace(self) -> None:
        """Switch to the overview page, which exists only in workspace mode.

        Routed directly instead of through ``_focus_destination``: that helper
        refuses while a working-tree rewrite is in flight, and arriving at a
        read-only page must not depend on what a panel is writing.
        """
        panel = self._workspace_panel
        if panel is None:
            show_toast(
                "The workspace overview needs a workspace "
                "(a .pigit-workspace.toml above this directory)",
                duration=2.5,
                kind=FeedbackKind.WARNING,
            )
            return
        self._close_detail_if_open()
        self._tab_view.route_to(panel.id)

    @bind_action(
        "next_panel",
        "tab",
        desc="Cycle to the next panel",
    )
    def next_panel(self) -> None:
        """Cycle focus to the next panel in the panel ring."""
        self._close_detail_if_open()
        self._cycle_panel(1)

    @bind_action(
        "prev_panel",
        "shift tab",
        desc="Cycle to the previous panel",
    )
    def prev_panel(self) -> None:
        """Cycle focus to the previous panel in the panel ring."""
        self._close_detail_if_open()
        self._cycle_panel(-1)

    def _panel_ring(self) -> tuple[Component, ...]:
        """Return the panels that Tab/Shift+Tab cycle through, in order."""
        return self._panel_nav.panel_ring()

    def _ring_index(self) -> int | None:
        """Index in the panel ring from the product TabView."""
        return self._panel_nav.ring_index()

    def _focus_destination(self, panel: Component) -> None:
        """Route the product TabView to *panel*."""
        self._panel_nav.focus_destination(panel)

    def _cycle_panel(self, step: int) -> None:
        """Move focus ``step`` positions around the panel ring."""
        self._panel_nav.cycle_panel(step)

    def _is_detail_open(self) -> bool:
        """True when Diff occupies the body ExclusiveView slot."""
        body = getattr(self, "_body_view", None)
        return body is not None and body.visible is self._diff_panel

    def _reveal_product(self) -> None:
        """Close Diff detail if open and resync SplitPane layout for the terminal."""
        if not self._is_detail_open():
            return
        self._body_view.show(self._split_pane)
        cols, _ = terminal_size()
        self._apply_body_widths(cols)

    def _close_detail_if_open(self) -> None:
        """Hide Diff detail without unmounting it; resync product layout."""
        self._reveal_product()

    def presentation_active(self) -> Component | None:
        """Presentation leaf: Diff when detail open, else product tab leaf."""
        if self._is_detail_open():
            return self._diff_panel
        tab = getattr(self, "_tab_view", None)
        if tab is None:
            return None
        return resolve_presentation_leaf(tab.visible)

    def navigate_product(self, target: str) -> None:
        """Close Diff detail if open, then route the product TabView."""
        self._reveal_product()
        tab = getattr(self, "_tab_view", None)
        if tab is not None:
            tab.route_to(target)

    def _handle_body_goto(self, **data) -> bool:
        """Own all EVT_GOTO: open Diff detail, or product panel navigation."""
        target = data.get("target")
        if target == "diff" or target is self._diff_panel:
            self._diff_panel.update(EVT_GOTO, **data)
            self._body_view.show(self._diff_panel)
            return True
        was_detail_open = self._is_detail_open()
        if was_detail_open:
            self._reveal_product()
        panel = self._panel_nav.resolve_panel(target)
        if panel is not None:
            self._panel_nav.focus_destination(panel)
            return True
        return was_detail_open

    @bind_action(
        "undo",
        "u",
        desc="Undo last action with confirmation (also reverses merge/rebase/cherry-pick)",
        tip="Undo",
    )
    def reverse_last_action(self) -> None:
        """Confirm, then reverse the most recent session action."""
        if self.refuse_on_workspace_overview("Undo"):
            return
        recent = self._session_history.peek(1)
        if not recent:
            show_toast(
                "Nothing to reverse — use '; reflog' to recover from reflog",
                duration=2.0,
                kind=FeedbackKind.WARNING,
            )
            return
        record = recent[0]
        self._alert_dialog.alert(
            f"Undo: {record.description}\nRun:  {record.describe_commands()}",
            lambda ok: self._do_reverse_last() if ok else None,
            kind=FeedbackKind.WARNING,
        )

    def _do_reverse_last(self) -> None:
        """Execute the reversal of the most recent session action."""
        # Reversals write the working tree too (restore/checkout/rewind), so
        # they take the same gate as the panel actions. Undoing a checkout
        # while another rewrite is mid-flight is how a `reset --hard` guard
        # reads a half-written tree and passes.
        if guard_worktree_busy(self._session.worktree_gate.busy):
            return
        recent = self._session_history.peek(1)
        was_checkout = bool(
            recent
            and any(
                cmd.op_type in ("checkout_branch", "rewind")
                for cmd in recent[0].commands
            )
        )
        result = self._session_history.reverse(self._git)
        if result.success:
            show_badge(result.message, duration=1.5, kind=FeedbackKind.SUCCESS)
            if was_checkout:
                # Undoing a checkout/rewind moved HEAD; point the commit list
                # at the new checkout.
                self._on_follow_head(self._git.get_head() or "HEAD")
            self._refresh_active_panel()
        else:
            show_toast(result.message, duration=2.0, kind=FeedbackKind.ERROR)

    @bind_action(
        "switch_repo",
        "@",
        desc="Switch repo or worktree in place (switcher sheet)",
        tip="Repos",
    )
    def open_repo_switcher(self) -> None:
        """Open the managed-repo switcher sheet (``@`` key or RepoSlot click).

        When search/overlays capture keys, ``@`` may be unreachable — use the
        Header RepoSlot click path instead (R6).

        In workspace mode the sheet lists the workspace's own members instead of
        the global managed list: ``@`` must not silently walk the user out of
        the workspace they started in.
        """
        if self._managed_repos is None and self._workspace is None:
            show_toast(
                NO_MANAGED_REPOS_MSG,
                duration=2.5,
                kind=FeedbackKind.WARNING,
            )
            return
        from .app_repo_switcher import (
            RepoSwitcherSheet,
            build_repo_switcher_entries,
        )

        if self._workspace is not None:
            self._open_workspace_switcher(RepoSwitcherSheet, build_repo_switcher_entries)
            return

        # Open instantly with the stored branch list, then refresh the meta in
        # the background — a synchronous full refresh (several git probes per
        # stale repo) would otherwise block the sheet from appearing. The
        # freshness-filtered refresh corrects rows once it lands.
        repos = self._managed_repos.load_repos()
        entries = build_repo_switcher_entries(
            repos,
            current_path=self._repo_path,
            cwd=self._repo_path,
        )
        panel = RepoSwitcherSheet(
            entries=entries,
            on_switch=self._switch_repo,
            on_add_current=self._add_current_and_switch,
            on_toggle_mode=self.open_worktree_picker,
        )
        sheet = show_sheet(
            panel,
            title_core=sheet_core("Switch repo"),
            edge="bottom",
            edge_fg=THEME.fg_accent,
        )

        token = self._repo_token

        def refresh_worker() -> list[str]:
            return list(self._managed_repos.refresh_meta())

        def apply_refresh(_names: list[str]) -> None:
            if token is not self._repo_token:
                return  # repo switched under the refresh
            if sheet is None or not sheet.open:
                return  # switcher closed or replaced before the refresh landed
            fresh = self._managed_repos.load_repos()
            panel.set_entries(
                build_repo_switcher_entries(
                    fresh,
                    current_path=self._repo_path,
                    cwd=self._repo_path,
                )
            )

        run_async(refresh_worker, apply_refresh)

    def _open_workspace_switcher(self, sheet_cls, build_entries) -> None:
        """Open the repo switcher over the workspace's own members.

        Rows render from :meth:`WorkspaceSnapshots.as_managed_map` so the
        existing row formatter is reused verbatim; the first paint shows paths
        only, because probing N repositories must not run on the UI thread.
        """
        panel = sheet_cls(
            entries=build_entries(
                self._workspace_switcher_repos,
                current_path=self._repo_path,
                cwd="",
            ),
            on_switch=self._switch_repo,
            on_toggle_mode=self.open_worktree_picker,
        )
        sheet = show_sheet(
            panel,
            title_core=sheet_core("Switch workspace repo"),
            edge="bottom",
            edge_fg=THEME.fg_accent,
        )

        snapshots = self._snapshots
        if snapshots is None:
            return
        token = self._repo_token

        def refresh_worker() -> dict[str, dict]:
            return snapshots.as_managed_map()

        def apply_refresh(repos: dict[str, dict]) -> None:
            if token is not self._repo_token:
                return  # repo switched under the refresh
            if sheet is None or not sheet.open:
                return  # switcher closed or replaced before the refresh landed
            panel.set_entries(build_entries(repos, current_path=self._repo_path, cwd=""))

        run_async(refresh_worker, apply_refresh)

    def open_worktree_picker(self) -> None:
        """Open the worktree list sheet (``w`` from repo switcher)."""
        from pigit.git.api import GitError
        from .app_worktree_picker import (
            WorktreePickerSheet,
            build_worktree_picker_entries,
        )

        try:
            worktrees = self._git.list_worktrees()
        except GitError as exc:
            show_toast(
                str(exc) or "Failed to list worktrees",
                duration=2.5,
                kind=FeedbackKind.ERROR,
            )
            return
        entries = build_worktree_picker_entries(worktrees, current_path=self._repo_path)
        panel = WorktreePickerSheet(
            entries=entries,
            on_switch=self._switch_repo,
            on_add=self._show_add_worktree_sheet,
            on_remove=self._confirm_remove_worktree,
            on_toggle_mode=self.open_repo_switcher,
        )
        show_sheet(
            panel,
            title_core=sheet_core("Switch worktree"),
            edge="bottom",
            edge_fg=THEME.fg_accent,
        )

    def _show_add_worktree_sheet(self) -> None:
        """Prompt for ``path [branch]`` then create a linked worktree."""
        self._add_worktree_input.clear()
        show_sheet(self._add_worktree_input, height=3, show_edge_rule=False)

    def _on_add_worktree_submit(self, raw: str) -> None:
        from pigit.git.api import GitError
        from .app_worktree_picker import parse_add_worktree_input

        raw = raw.strip()
        if not raw:
            dismiss_sheet()
            return
        try:
            target, branch = parse_add_worktree_input(raw)
        except ValueError:
            show_toast("Enter a worktree path", duration=2.0, kind=FeedbackKind.WARNING)
            return
        try:
            self._git.add_worktree(target, branch, new=True)
        except GitError as exc:
            show_toast(
                str(exc) or "Failed to add worktree",
                duration=3.0,
                kind=FeedbackKind.ERROR,
            )
            return
        dismiss_sheet()
        show_toast(f"Added worktree {target}", duration=1.5, kind=FeedbackKind.SUCCESS)
        self._switch_repo(target)

    def _confirm_remove_worktree(self, info) -> None:
        """Confirm remove with M1 session guard and dirty --force flow."""
        from pathlib import Path

        from pigit.git.api import GitError, WorktreeInfo

        if not isinstance(info, WorktreeInfo):
            return
        try:
            session = str(Path(self._repo_path).resolve())
            target = str(Path(info.path).resolve())
        except OSError:
            session = self._repo_path
            target = info.path
        if target == session:
            show_toast(
                "Cannot remove the worktree you are in",
                duration=2.5,
                kind=FeedbackKind.WARNING,
            )
            return
        if info.is_main:
            show_toast(
                "Cannot remove the main worktree",
                duration=2.5,
                kind=FeedbackKind.WARNING,
            )
            return

        def _do_remove(*, force: bool) -> None:
            try:
                self._git.remove_worktree(info.path, force=force)
            except GitError as exc:
                show_toast(
                    str(exc) or "Failed to remove worktree",
                    duration=3.0,
                    kind=FeedbackKind.ERROR,
                )
                return
            dismiss_sheet()
            show_toast(
                f"Removed worktree {info.path}",
                duration=1.5,
                kind=FeedbackKind.SUCCESS,
            )
            self.open_worktree_picker()

        dirty = False
        try:
            dirty = bool(self._git.is_worktree_dirty(path=info.path))
        except Exception:
            dirty = False

        if dirty:

            def on_force(ok: bool) -> None:
                if ok:
                    _do_remove(force=True)

            self._alert_dialog.alert(
                f"Worktree is dirty. Remove with --force?\n{info.path}",
                on_force,
                kind=FeedbackKind.ERROR,
            )
            return

        def on_confirm(ok: bool) -> None:
            if ok:
                _do_remove(force=False)

        self._alert_dialog.alert(
            f"Remove worktree?\n{info.path}",
            on_confirm,
            kind=FeedbackKind.WARNING,
        )

    def open_panel_picker(self, event: MouseEvent) -> None:
        """Open the anchored panel picker from a TabSlot click.

        Uses Header + TabSlot geometry for a 0-based Popup offset (below the
        full header strip, optionally nudged by the click column). Mouse-only
        entry — keyboard ``1-4`` remain the direct panel shortcuts.
        """
        header = self._header
        slot = self._tab_slot
        from .app_anchored_picker import (
            PanelPicker,
            build_panel_picker_entries,
            panel_picker_anchor,
        )

        anchor_row, anchor_col = panel_picker_anchor(
            header_x=header.x,
            header_y=header.y,
            header_height=header._size[1],
            slot_y=slot.y,
            click_col=event.col,
        )

        picker = PanelPicker(
            entries=build_panel_picker_entries(self._panel_nav),
            on_select=self._on_panel_picker_select,
        )
        self._show_anchored_popup(picker, (anchor_row, anchor_col))

    def open_diff_file_picker(self, global_row: int, global_col: int) -> None:
        """Open an anchored file list popup for the current commit diff."""
        paths = self._diff_panel.file_paths
        if not paths:
            return
        from .app_anchored_picker import FilePicker

        cur = self._diff_panel.current_file_index()
        picker = FilePicker(
            entries=paths,
            current_index=max(0, cur),
            on_select=self._on_diff_file_picker_select,
        )
        self._show_anchored_popup(picker, (global_row, global_col))

    def _show_anchored_popup(self, picker: Component, offset: tuple[int, int]) -> Popup:
        """Show an anchored modal popup for ``picker`` at a 0-based offset.

        Shared by the panel and file pickers: dismiss existing overlays, build
        the dismiss-on-miss ``Popup`` shell, and run the resize/show/session
        lifecycle.
        """
        dismiss_sheet()
        self._dismiss_open_modal()
        popup = Popup(
            picker,
            offset=offset,
            dismiss_on_miss=True,
            exit_key=keys.KEY_ESC,
        )
        self._panel_picker_popup = popup
        cols, rows = terminal_size()
        popup.resize((cols, rows))
        popup.show()
        popup.begin_session()
        if self._root is not None:
            self._root._focus_manager.sync_focus_to_overlay_or_leaf()
        return popup

    def _on_diff_file_picker_select(self, index: int) -> None:
        """Jump the DiffViewer to the selected file section after picker dismiss."""
        self._diff_panel.jump_to_file(index)

    def _dismiss_open_modal(self) -> None:
        """Close any open MODAL before opening the anchored picker.

        Defensive: TabSlot is unreachable while a modal is open (MODAL misses
        are swallowed by the root), so this only fires on layer-stack residue —
        the realistic path is ``dismiss_sheet`` above for non-modal sheets.
        """
        root = self._root
        if root is None:
            return
        top = root._layer_stack.top(LayerKind.MODAL)
        if top is None or not getattr(top, "open", False):
            return
        end_session = getattr(top, "end_session", None)
        if callable(end_session):
            end_session()
        hide = getattr(top, "hide", None)
        if callable(hide):
            hide()
        root._focus_manager.sync_focus_to_overlay_or_leaf()

    def _on_panel_picker_select(self, panel: Component) -> None:
        """Switch product panel after the picker dismisses itself via toggle."""
        self._close_detail_if_open()
        self._panel_nav.focus_destination(panel)

    def _add_current_and_switch(self, path: str) -> None:
        """Add ``path`` to ManagedRepos, then switch the TUI session to it."""
        if self._managed_repos is None:
            show_toast(
                NO_MANAGED_REPOS_MSG,
                duration=2.5,
                kind=FeedbackKind.WARNING,
            )
            return
        added = self._managed_repos.add_repos([path])
        if not added and path not in {
            info.get("path") for info in self._managed_repos.load_repos().values()
        }:
            show_toast(
                "Could not add current repo",
                duration=2.0,
                kind=FeedbackKind.ERROR,
            )
            return
        self._switch_repo(path)

    @bind_action("bisect", "B", desc="Open bisect sheet", tip="Bisect")
    def open_bisect_sheet(self) -> None:
        """Open the bisect status/control sheet (``B``)."""
        if self.refuse_on_workspace_overview("Bisect"):
            return
        from .app_bisect import BisectSheet, guard_sequencer_active

        if guard_sequencer_active(self._git):
            return
        panel = BisectSheet(
            git=self._git,
            on_start=self._show_bisect_start_input,
            on_confirm_reset=self._confirm_bisect_reset,
            on_operation=self._refresh_after_bisect_operation,
            on_done=dismiss_sheet,
        )
        show_sheet(
            panel,
            title_core=sheet_core("Bisect"),
            edge="bottom",
            edge_fg=THEME.fg_accent,
        )

    def _refresh_after_bisect_operation(self) -> None:
        """Refresh git VMs and header after a bisect operation moved HEAD."""
        self._refresh_git_vms()
        self._schedule_reload_header()

    def _show_bisect_start_input(self) -> None:
        """Prompt for good/bad refs to start a bisect session."""
        self._bisect_start_input.clear()
        show_sheet(self._bisect_start_input, height=3, show_edge_rule=False)

    def _on_bisect_start_submit(self, raw: str) -> None:
        """Parse refs, start bisect, then reopen the status sheet."""
        from pigit.git.api import GitError
        from .app_bisect import guard_sequencer_active, parse_bisect_start_input

        raw = raw.strip()
        if not raw:
            dismiss_sheet()
            return
        try:
            good, bad = parse_bisect_start_input(raw)
        except ValueError:
            show_toast(
                "Enter a good ref (or 'good bad')",
                duration=2.0,
                kind=FeedbackKind.WARNING,
            )
            return
        if guard_sequencer_active(self._git):
            return
        try:
            self._git.bisect_start(good, bad)
        except GitError as exc:
            show_toast(str(exc), duration=3.0, kind=FeedbackKind.ERROR)
            return
        dismiss_sheet()
        self._refresh_after_bisect_operation()
        show_toast("Bisect started", duration=1.5, kind=FeedbackKind.SUCCESS)
        self.open_bisect_sheet()

    def _confirm_bisect_reset(self) -> None:
        """Confirm then reset the active bisect session."""

        def on_confirm(confirmed: bool) -> None:
            if not confirmed:
                return
            from pigit.git.api import GitError

            try:
                self._git.bisect_reset()
            except GitError as exc:
                show_toast(
                    str(exc) or "Failed to reset bisect",
                    duration=3.0,
                    kind=FeedbackKind.ERROR,
                )
                return
            self._refresh_after_bisect_operation()
            dismiss_sheet()
            show_toast("Bisect reset", duration=1.5, kind=FeedbackKind.SUCCESS)

        self._alert_dialog.alert(
            "Reset bisect and return to the pre-bisect branch?",
            on_confirm,
        )

    @bind_action(
        "recent",
        "U",
        desc="Open recent actions sheet (confirm before reversing)",
        tip="Recent",
    )
    def open_recent_actions(self) -> None:
        """Open the RecentActionsPanel sheet overlay."""
        if self.refuse_on_workspace_overview("Recent actions"):
            return
        from .app_recent_actions import RecentActionsPanel

        def _on_done() -> None:
            dismiss_sheet()
            self._refresh_active_panel()

        panel = RecentActionsPanel(
            self._session_history,
            self._git,
            on_done=_on_done,
            confirm_reverse=self._confirm_reverse_range,
            get_worktree_busy=lambda: self._session.worktree_gate.busy,
        )
        show_sheet(panel, title_core=sheet_core("Recent"), edge_fg=THEME.fg_accent)

    def _confirm_reverse_range(
        self, records: list[HistoryRecord], do_reverse: Callable[[], None]
    ) -> None:
        """Confirm reversing ``records`` (newest-first) before executing.

        One record shows the action and its reversal command; a range shows
        the count plus one line per record so the user sees the full blast
        radius.
        """
        if len(records) == 1:
            record = records[0]
            message = f"Undo: {record.description}\nRun:  {record.describe_commands()}"
        else:
            lines = "\n".join(
                f"  - {r.description}: {r.describe_commands()}" for r in records
            )
            message = f"Undo {len(records)} actions:\n{lines}"
        self._alert_dialog.alert(
            message,
            lambda ok: do_reverse() if ok else None,
            kind=FeedbackKind.WARNING,
        )

    def toggle_side_preview(self) -> None:
        """Toggle the side preview that belongs to the focused panel."""
        if self._is_detail_open():
            return
        active = resolve_presentation_leaf(self._tab_view.visible)
        if not isinstance(
            active, (StatusPanel, StashPanel, BranchPanel, WorkspacePanel)
        ):
            return
        cols, _ = terminal_size()
        if cols < self.LARGE_SCREEN_COLS:
            # The preview is a wide-screen convenience, not the only way to
            # see this content, so name the route that still works.
            if isinstance(active, WorkspacePanel):
                fallback = "Enter opens the repository"
            elif isinstance(active, (StatusPanel, StashPanel)):
                fallback = "Enter shows the full diff"
            else:
                fallback = "The Graph tab has the log"
            show_toast(
                f"Preview needs {self.LARGE_SCREEN_COLS} columns. {fallback}",
                duration=2.0,
                kind=FeedbackKind.WARNING,
            )
            return
        if isinstance(active, (StatusPanel, StashPanel, WorkspacePanel)):
            self._diff_preview_wanted = not self._diff_preview_wanted
            showing = self._diff_preview_wanted
            hidden = self._preview_panel
        else:
            self._log_graph_wanted = not self._log_graph_wanted
            showing = self._log_graph_wanted
            hidden = self._log_graph_preview
        self._apply_body_widths(cols)
        if showing:
            if self._tab_view.visible is not None:
                self._tab_view.visible.emit(EVT_SELECTION_CHANGED)
        elif isinstance(hidden, PreviewPanel):
            hidden.reset()  # drop the request too, or showing it again stays blank
        elif hidden is not None:
            hidden.clear()
        renderer = get_renderer()
        if renderer is not None:
            renderer.clear_cache()
        request_render()

    @bind_action("inspector", "I", desc="Inspect selection", tip="Inspector")
    def open_inspector(self) -> None:
        """Open a frozen top-edge snapshot of the current selection.

        The snapshot build spawns several git subprocesses, so it runs on an
        AsyncTask worker; the sheet appears immediately with a loading hint.
        """
        if self.refuse_on_workspace_overview("Inspect"):
            return
        active = self.presentation_active()
        if not isinstance(active, InspectorHost):
            show_toast(
                "No inspector for this view",
                duration=1.5,
                kind=FeedbackKind.INFO,
            )
            return
        self._cancel_inspector_load()
        token = object()
        self._inspector_token = token
        placeholder = InspectorSheet([[Segment("Inspecting…", fg=THEME.fg_dim)]])
        placeholder_sheet = show_sheet(
            placeholder, height=3, edge="top", edge_fg=THEME.fg_accent
        )

        def load() -> InspectorSnapshot | None:
            return active.get_inspector_snapshot()

        def apply(snapshot: InspectorSnapshot | None) -> None:
            if token != self._inspector_token:
                return  # superseded by a newer I press
            if placeholder_sheet is None or not placeholder_sheet.open:
                return  # user closed the inspector while it was loading
            dismiss_sheet()
            if snapshot is None:
                show_toast(
                    "Nothing to inspect",
                    duration=1.5,
                    kind=FeedbackKind.INFO,
                )
                return
            lines = InspectorSheet.format(snapshot)
            sheet = InspectorSheet(lines)
            show_sheet(sheet, edge="top", max_fraction=0.5, edge_fg=THEME.fg_accent)

        self._inspector_task = run_async(
            load, self._guard_repo(self._repo_token, apply)
        )

    def _cancel_inspector_load(self) -> None:
        """Invalidate any in-flight inspector load so its result is dropped."""
        self._inspector_token = None
        if self._inspector_task is not None:
            self._inspector_task.cancel()
            self._inspector_task = None

    @bind_action("quit", "Q", "q", desc="Quit Pigit", tip="Quit")
    def quit(self, *, exit_code: int = 0, result_message: str | None = None):
        """Quit, asking first when background work is still running.

        Quitting is not instant: the interpreter joins every worker thread on
        the way out, so a pull against an unreachable remote would leave the
        process hanging with the terminal already restored and nothing saying
        why. Asking turns that into a choice.
        """
        pending = pending_count()
        if not pending:
            raise ExitEventLoop(
                "Quit", exit_code=exit_code, result_message=result_message
            )

        def on_answer(confirmed: bool) -> None:
            if not confirmed:
                return
            shutdown_pending_tasks()
            # Raises from inside the dialog callback: the exception unwinds
            # through the event loop exactly as it would from the key handler.
            raise ExitEventLoop(
                "Quit",
                exit_code=exit_code,
                result_message=result_message,
                force=True,
            )

        if not self._alert_dialog.alert(
            f"{pending} background operation(s) still running. Quit anyway?",
            on_answer,
            kind=FeedbackKind.WARNING,
        ):
            # Another modal owns the screen, so the question cannot be asked.
            # Refusing to quit would strand the user behind it; quit normally
            # instead — that is the pre-existing behaviour, not a new hang.
            logging.warning("Quit confirmation blocked by another modal")
            raise ExitEventLoop(
                "Quit", exit_code=exit_code, result_message=result_message
            )

    @bind_action(
        "push", "P", desc="Push current branch (set upstream if needed)", tip="Push"
    )
    def push_upstream(self) -> None:
        """Push HEAD; confirm ``git push -u`` when no upstream is configured."""
        if self.refuse_on_workspace_overview("Push"):
            return
        self._network_git.run("push")

    @bind_action("pull", "F", desc="Pull current branch from upstream", tip="Pull")
    def pull_upstream(self) -> None:
        """Pull into HEAD from its configured upstream (non-interactive)."""
        if self.refuse_on_workspace_overview("Pull"):
            return
        self._network_git.run("pull")

    # Actions reached by name rather than by key. Binding them here is what
    # puts them in the palette and in Help; none has a chord of its own yet,
    # so they carry no keys and no footer tip.

    @bind_action("fetch", desc="Fetch from remote")
    def fetch_remote(self) -> None:
        """Fetch without merging; the sequencer reports the outcome."""
        if self.refuse_on_workspace_overview("Fetch"):
            return
        self._sequencer.run_git_action("fetch")

    @bind_action("continue_merge", desc="Continue merge")
    def continue_merge_action(self) -> None:
        """Resume a merge whose conflicts have been resolved."""
        if self.refuse_on_workspace_overview("Continue merge"):
            return
        self._continue_merge()

    @bind_action("rebase_continue", desc="Continue rebase")
    def rebase_continue(self) -> None:
        if self.refuse_on_workspace_overview("Continue rebase"):
            return
        self._sequencer.run_rebase_control("continue")

    @bind_action("rebase_abort", desc="Abort rebase")
    def rebase_abort(self) -> None:
        if self.refuse_on_workspace_overview("Abort rebase"):
            return
        self._sequencer.run_rebase_control("abort")

    @bind_action("rebase_skip", desc="Skip rebase step")
    def rebase_skip(self) -> None:
        if self.refuse_on_workspace_overview("Skip rebase step"):
            return
        self._sequencer.run_rebase_control("skip")

    @bind_action("cherry_pick_continue", desc="Continue cherry-pick")
    def cherry_pick_continue(self) -> None:
        if self.refuse_on_workspace_overview("Continue cherry-pick"):
            return
        self._sequencer.run_cherry_pick_control("continue")

    @bind_action("cherry_pick_abort", desc="Abort cherry-pick")
    def cherry_pick_abort(self) -> None:
        if self.refuse_on_workspace_overview("Abort cherry-pick"):
            return
        self._sequencer.run_cherry_pick_control("abort")

    @bind_action("cherry_pick_skip", desc="Skip cherry-pick")
    def cherry_pick_skip(self) -> None:
        if self.refuse_on_workspace_overview("Skip cherry-pick"):
            return
        self._sequencer.run_cherry_pick_control("skip")

    def _on_palette_vm_items_changed(self, _items: object) -> None:
        """Refresh palette arg candidates when branch/status lists update."""
        self._palette.refresh_candidates()

    def _dismiss_palette(self) -> None:
        """Dismiss the palette sheet from the root and drop VM subscriptions."""
        for unsub in self._palette_vm_unsubs:
            unsub()
        self._palette_vm_unsubs.clear()
        if self._root is not None:
            self._root.dismiss_sheet()

    def resize(self, size: tuple[int, int]) -> None:
        """Recompute layout widths on terminal resize.

        The event loop resizes the component tree after this returns.
        """
        cols, _ = size
        was_large = self._is_large_screen
        self._is_large_screen = cols >= self.LARGE_SCREEN_COLS
        self._apply_body_widths(cols)
        if was_large and not self._is_large_screen:
            for panel in (self._preview_panel, self._log_graph_preview):
                if panel is not None:
                    panel.clear()
        if not was_large and self._is_large_screen:
            if self._tab_view.visible is not None:
                self._tab_view.visible.emit(EVT_SELECTION_CHANGED)

    def _refresh_list_panel(self, panel: Component) -> None:
        """Refresh a list panel via an overridden ``refresh`` or its ViewModel."""
        from pigit.termui.component import Component as ComponentBase

        if type(panel).refresh is not ComponentBase.refresh:
            panel.refresh()
            return
        vm = getattr(panel, "_vm", None)
        if vm is not None and hasattr(vm, "refresh"):
            vm.refresh()

    def _refresh_active_panel(self) -> None:
        """Imperative refresh of the currently presented product panel.

        Used after actions (rebase/merge done, etc.). Skips when a MODAL or
        SHEET is open (toasts do not block). Does not call ``request_render``;
        ViewModel refresh uses AsyncTask and Signal subscribers render.
        Skips while Diff detail is open (do not refresh a hidden list).
        """
        if self._is_detail_open():
            return
        active = resolve_presentation_leaf(self._tab_view.visible)
        if active is None:
            return
        if self._root is not None and should_defer_repo_refresh(self._root):
            return
        self._refresh_list_panel(active)

    def _on_rebase_request(self, target: str) -> None:
        """Open the interactive-rebase todo panel for ``target``."""
        self._sequencer.on_rebase_request(target)

    def on_event(self, action: EventType, **data) -> bool:
        """Bridge bubbled events to the framework bus; enrich cross-cutting events.

        Application-level handlers (e.g. merge workflow) run after enrichment.
        Header, footer, and preview updates are handled by their own
        bus subscribers.
        """
        if action is EVT_GOTO:
            return self._handle_body_goto(**data)
        if action in (EventType("mode_changed"), EVT_SELECTION_CHANGED):
            data.setdefault("active", self.presentation_active())
        if action is EventType("action_requested") and data.get("cmd") == "merge":
            self._on_merge_request(data["source"], data["target"])
            return True
        if action is EventType("action_requested") and data.get("cmd") == "rebase":
            self._on_rebase_request(data["target"])
            return True
        if action is EventType("action_requested") and data.get("cmd") == "cherry-pick":
            self._on_cherry_pick(data["sha"], bool(data.get("is_merge")))
            return True
        if action is EventType("action_requested") and data.get("cmd") == "show-log":
            self._on_show_log(data["ref"])
            return True
        if action is EventType("action_requested") and data.get("cmd") == "follow-head":
            self._on_follow_head(data["ref"])
            return True
        return self._event_bus.publish(action, **data)

    def refuse_on_workspace_overview(self, verb: str) -> bool:
        """Refuse a repository-wide action while the overview page has the keyboard.

        The overview lists other repositories, so its cursor says nothing about
        which repository the action would land in: pushing, undoing or aborting
        a rebase from here would hit the session's repository while the user is
        looking at a different one. Guarding the actions rather than binding
        their keys on that page keeps Help's key column one key wide, and covers
        the actions that have no key at all (fetch, rebase abort, ...).

        Args:
            verb: What the action would do, for the toast.

        Returns:
            True when the action was refused and must not run.
        """
        panel = self._workspace_panel
        tab = getattr(self, "_tab_view", None)
        # Identity, not ``presentation_active()``: that walks the component tree
        # looking for a leaf, and these actions run before the UI exists in
        # tests and during teardown, where the walk has nothing to stop it.
        if panel is None or tab is None or getattr(tab, "visible", None) is not panel:
            return False
        show_toast(
            f"{verb} — press Enter to open that repository first",
            duration=2.5,
            kind=FeedbackKind.WARNING,
        )
        return True

    def _resolve_active_panel(self) -> Component | None:
        """Return the currently presented active panel, or None."""
        if self._root is None:
            return None
        return self.presentation_active()

    def _pin_log_ref(self, ref: str, *, announce: bool = True) -> None:
        """Pin the Commit log to ``ref``; announce unless it is the checkout."""
        self._commit_vm.set_log_ref(ref)
        if announce and not self._commit_vm.viewing_checkout_log():
            show_toast(f"Showing log: {ref}", duration=1.5, kind=FeedbackKind.INFO)

    def _on_show_log(self, ref: str) -> None:
        """Pin Commit log to ``ref`` and open the Commit tab."""
        self._pin_log_ref(ref)
        already_on_commit = self._tab_view.visible is self._commit_panel
        self.navigate_product("commit")
        if already_on_commit:
            # Already on Commit (route_to no-ops); refresh the title directly.
            self._commit_panel._publish_tab_title()

    def _on_follow_head(self, ref: str) -> None:
        """After a HEAD move, point the commit list at the new checkout."""
        reset = self._commit_vm.follow_head(ref)
        if reset:
            show_toast(
                f"Log pin reset to {ref}",
                duration=2.0,
                kind=FeedbackKind.WARNING,
            )
        self._commit_panel._publish_tab_title()

    def palette_rows(self) -> dict[str, ExecutableBinding]:
        """Every action the user can take right now, keyed by action id."""
        return {
            row.action: row
            for _title, rows in self.collect_binding_groups()
            for row in rows
        }

    def palette_catalog(self) -> list[PaletteItem]:
        """The palette's entries: every visible action, in the order it shows.

        Built from the same groups Help reads, so a binding cannot be described
        one way in Help and another here. The id is the action id -- what the
        palette hands back to :meth:`_on_palette_execute` -- and the label is
        the description, which is already written for a person to read.
        """
        rows = self.palette_rows()
        repeated = Counter(row.desc for row in rows.values())
        items: list[PaletteItem] = []
        for action, row in rows.items():
            label = row.desc
            if repeated[label] > 1:
                # Descriptions repeat: several panels have a "Next row", and
                # ``status.next``/``status.previous`` share one inside a panel.
                # Say which is which, by the action's own last segment.
                tail = action.rsplit(".", 1)[-1]
                siblings = [o for o, r in rows.items() if r.desc == label]
                if sum(1 for o in siblings if o.rsplit(".", 1)[-1] == tail) == 1:
                    label = f"{label} · {tail}"
            items.append(PaletteItem(action, label=label))
        # A description can itself read like a disambiguated one, so the pass
        # above cannot promise uniqueness. The action id can: it is unique, so
        # appending it to whatever still collides settles it for good.
        seen = Counter(item.label for item in items)
        return [
            (
                item
                if seen[item.label] == 1
                else item._replace(label=f"{item.label} · {item.id}")
            )
            for item in items
        ]

    def _on_palette_execute(self, cmd: str) -> None:
        """Run the palette entry *cmd* names, or report that there is none."""
        from pigit.app_command_palette import PARAMETERIZED_ACTIONS

        stripped = cmd.strip()
        space = stripped.find(" ")
        if space < 0:
            action, arg = stripped.lower(), ""
        else:
            action, arg = stripped[:space].lower(), stripped[space + 1 :].lstrip()

        # Checked first because a parameterized id is bare ("merge") while a
        # binding id always carries its namespace ("branch.merge"). They cannot
        # collide today; this keeps that true as bindings are added.
        if action in PARAMETERIZED_ACTIONS:
            self._dispatch_parameterized_palette(action, arg)
            return

        row = self.palette_rows().get(action)
        if row is None:
            show_toast(
                f"Unknown command: {cmd}",
                duration=1.5,
                kind=FeedbackKind.WARNING,
            )
            return
        row.invoke()

    def _resolve_index(
        self,
        items: list[T],
        key_fn: Callable[[T], str],
        arg: str,
    ) -> int | None:
        """Return the first index whose key equals *arg*, or None."""
        for idx, item in enumerate(items):
            if key_fn(item) == arg:
                return idx
        return None

    def _toast_palette_result(self, result) -> None:
        """Show action result and refresh VMs when the action asks for it."""
        if report_nonerror(result):
            return
        kind = FeedbackKind.SUCCESS if result.success else FeedbackKind.ERROR
        show_toast(result.message, duration=1.5 if result.success else 2.0, kind=kind)
        if result.success and result.should_refresh:
            self._refresh_git_vms()
            self._schedule_reload_header()

    def _dispatch_parameterized_palette(self, action: str, arg: str) -> None:
        """Route parameterized palette commands with a resolved argument."""
        if action == "reflog":
            self._recover_from_reflog(arg)
            return
        if action in ("checkout", "merge"):
            kind = "branch"
            idx = self._resolve_index(
                self._branch_vm.items.value, lambda b: b.name, arg
            )
        else:
            kind = "file"
            idx = self._resolve_index(
                self._status_vm.items.value, lambda f: f.get_file_str(), arg
            )

        if idx is None:
            show_toast(
                f"No matching {kind}: {arg}",
                duration=1.5,
                kind=FeedbackKind.WARNING,
            )
            return

        if action == "checkout":
            result = self._branch_vm.checkout(idx)
            self._toast_palette_result(result)
            return
        if action == "merge":
            self._on_merge_request(arg, self._branch_vm.current_branch())
            return
        if action == "stage":
            if not self._status_vm.needs_stage(idx):
                show_toast(
                    "already staged",
                    duration=1.5,
                    kind=FeedbackKind.WARNING,
                )
                return
            result = self._status_vm.stage(idx)
            self._toast_palette_result(result)
            return
        if action == "gitignore":
            result = self._status_vm.ignore(idx)
            self._toast_palette_result(result)
            return

    def _resolve_reflog_entry(self, arg: str) -> ReflogEntry | None:
        """Resolve a reflog dispatch arg to one entry.

        Accepted forms, in order: exact refish (``HEAD@{n}``), exact/7-char sha
        prefix, then the shortest message containing the needle.
        """
        entries = self._git.list_reflog()
        if not entries:
            return None
        needle = arg.strip().lower()
        if not needle:
            return None
        for entry in entries:
            if entry.refish.lower() == needle:
                return entry
        for entry in entries:
            if entry.sha.lower() == needle or entry.sha[:7].lower() == needle:
                return entry
        matches = [e for e in entries if needle in e.message.lower()]
        if matches:
            return min(matches, key=lambda e: len(e.message))
        return None

    def _recover_from_reflog(self, arg: str) -> None:
        """Confirm, then hard-reset HEAD to a reflog entry (u-reversible)."""
        entry = self._resolve_reflog_entry(arg)
        if entry is None:
            show_toast(
                f"No reflog entry matches: {arg}",
                duration=1.5,
                kind=FeedbackKind.WARNING,
            )
            return
        self._alert_dialog.alert(
            f"Recover to {entry.sha[:7]} ({entry.message} · "
            f"{relative_time(entry.when)})\n"
            f"Run: git reset --hard {entry.sha[:7]}\n"
            "Later commits leave the branch (recoverable from the reflog)",
            lambda ok: self._do_recover_reflog(entry) if ok else None,
            kind=FeedbackKind.ERROR,
        )

    def _do_recover_reflog(self, entry: ReflogEntry) -> None:
        """Execute a reflog recovery: dirty guard + hard reset + rewind record.

        Reuses ``rewind_head`` for the dirty guard and hard reset, then
        records a rewind point so the recovery itself is ``u``-reversible.
        """
        git = self._git
        pre_sha = git.resolve_head_sha()
        result = rewind_head({"pre_sha": entry.sha}, git)
        if not result.success:
            show_toast(result.message, duration=3.0, kind=FeedbackKind.ERROR)
            return
        push_rewind(
            self._session_history,
            f"Recover to {entry.sha[:7]}",
            pre_sha,
            panel_hint="Branch",
        )
        self._on_follow_head(git.get_head() or "HEAD")
        self._refresh_active_panel()
        show_badge(result.message, duration=1.5, kind=FeedbackKind.SUCCESS)

    @property
    def _network_sync_busy(self) -> bool:
        """Backward-compatible busy flag for network push/pull."""
        return self._network_git.busy

    @_network_sync_busy.setter
    def _network_sync_busy(self, value: bool) -> None:
        self._network_git.busy = value

    def _handle_pull_conflict(self, message: str) -> None:
        """Delegate to NetworkGit.handle_pull_conflict()."""
        self._network_git.handle_pull_conflict(message)

    def _refresh_git_vms(self) -> None:
        """Refresh Status, Branch, and Commit VMs (safe while a palette overlay is open)."""
        self._status_vm.refresh()
        self._branch_vm.refresh()
        self._commit_vm.refresh()

    def _on_cherry_pick(self, sha: str, is_merge: bool) -> None:
        """Delegate to SequencerControl.on_cherry_pick()."""
        self._sequencer.on_cherry_pick(sha, is_merge)

    def _on_merge_request(self, source: str, target: str) -> None:
        """Delegate to MergeWorkflow.on_merge_request()."""
        self._merge_workflow.on_merge_request(source, target)

    def _record_rewind(self, description: str, pre_sha: str) -> None:
        """Record a HEAD-moving operation for later ``u`` reversal."""
        push_rewind(self._session_history, description, pre_sha, panel_hint="Branch")

    def _workspace_diff_loader(
        self, repo_path: str, rel: str, xy: str
    ) -> tuple[list[str], DiffType]:
        """Diff one file of any workspace repository (worker thread).

        Delegates to :func:`pigit.workspace.load_diff`, which derives the diff
        side from the porcelain status instead of from a view model — the
        overview previews repositories the session has not opened.
        """
        return load_diff(self._git_api, repo_path, rel, xy)

    def _load_diff_source(
        self,
        repo_path: str,
        path: str,
        old_sha: str | None,
        new_sha: str | None,
        _diff_type: DiffType,
    ) -> tuple[list[str] | None, list[str] | None] | None:
        """Fetch full-file side sources for one diff file (worker thread).

        Generic composition: ``cat-file`` first for any side whose blob hash
        is in the object store, falling back to a worktree disk read — which
        only fires for the new side of an unstaged diff (the worktree blob is
        not stored). All-zero / unloaded sides yield ``None``.
        """
        git = GitApi(path=repo_path) if repo_path else self._git
        old_lines = git.load_blob(old_sha) if old_sha else None
        new_lines = git.load_blob(new_sha) if new_sha else None
        # Disk fallback only when the new side genuinely exists (hashes are
        # stored for staged/commit sides; a deleted file has no new side).
        if new_lines is None and new_sha is not None and path:
            new_lines = git.load_worktree_file(path)
        return old_lines, new_lines

    def _confirm_push_and_finish(self, target: str, source: str) -> None:
        """Delegate to MergeWorkflow.confirm_push_and_finish()."""
        self._merge_workflow.confirm_push_and_finish(target, source)

    def _finish_merge_checkout(self, target: str, source: str) -> None:
        """Delegate to MergeWorkflow.finish_merge_checkout()."""
        self._merge_workflow.finish_merge_checkout(target, source)

    def _continue_merge(self) -> None:
        """Delegate to MergeWorkflow.continue_merge()."""
        self._merge_workflow.continue_merge()

    def _report_unusable_workspace(self) -> None:
        """Explain why a workspace could not produce a repository to open.

        A silently empty TUI is the worst outcome here: every member is listed
        with the reason git gave, so a typo in the config file and a directory
        nobody ran ``git init`` in are told apart without reading logs. Paths go
        through ``echo_plain`` because markup would eat any ``@`` in them.
        """
        workspace = self._workspace
        if workspace is None:
            return
        console = Console()
        console.echo("@bold(@red(fatal:)) no usable repository in workspace")
        console.echo_plain(f"  workspace: {workspace.root}")
        console.echo_plain(f"  config:    {workspace.path}")
        console.echo_plain("")
        states = self._snapshots.probe() if self._snapshots is not None else []
        for state in states:
            reason = state.error or state.state
            console.echo_plain(f"  {state.name:<16} {reason:<30} {state.path}")
        console.echo_plain("")
        console.echo(
            "@dim(Fix @green([workspace].repos) in the config file,"
            " or run @green(git init) in one of the listed paths.)"
        )

    def run(self):
        if not self._repo_path:
            if self._workspace is not None:
                self._report_unusable_workspace()
                return
            Console().echo(
                "@bold(@red(fatal:)) not a git repository"
                " (or any of the parent directories): .git\n"
                "\n"
                "Pigit needs a git repository to start.\n"
                "@dim(Use @green(cd) to enter one,"
                " or @green(pigit --help) to see available commands.)"
            )
            return
        try:
            self._run_body()
        except ExitEventLoop as e:
            if e.exit_code != 0:
                print(f"\n{e}\n")
