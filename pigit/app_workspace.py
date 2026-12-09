"""
Module: pigit/app_workspace.py
Description: Workspace overview panel — every member repository in one list.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from pigit.termui import (
    EVT_SELECTION_CHANGED,
    is_on_visible_paint_path,
    FeedbackKind,
    bind_action,
    palette,
    run_async,
    Segment,
    show_toast,
)
from pigit.termui.wcwidth_table import wcswidth
from pigit.termui.widgets import ACCENT_BAR, OptionList, SectionRule

from .app_row_slots import SLOT_ICON_W, SLOT_STATUS_W, icon_lane, status_lane
from .app_theme import THEME
from .app_workspace_rows import (
    WorkspaceRow,
    build_workspace_rows,
    initial_folded,
    label_fg,
    status_fg,
)
from .ext.utils import adjudgment_type, resolve_icon, resolve_nerd_icons
from .workspace import printable

if TYPE_CHECKING:
    from .config_data import AppConfig
    from .workspace import WorkspaceRepoState, WorkspaceSnapshots

#: Width below which a repo row drops its right-hand summary.
COMPACT_COLS = 100
#: Width below which every row drops its right-hand column.
NARROW_COLS = 72
#: Cells kept between the name column and the right-hand block.
GAP_COLS = 2
#: Rows are rebuilt from scratch on every refresh; ``SUMMARY_MARK`` (see
#: :mod:`pigit.app_workspace_rows`) keeps a summary row's identity distinct from
#: the repo row above it so the cursor can be put back where it was.


class WorkspacePanel(OptionList):
    """Read-only overview of every repository in the workspace.

    The panel owns no ViewModel: rows come from one `git status` per member
    (see :class:`pigit.workspace.WorkspaceSnapshots`) and every write stays on
    the repository the session has open. ``Enter`` is therefore the only way
    out of here and into a repository's own panels.
    """

    CURSOR = ACCENT_BAR
    CURSOR_ACCENT = True
    keymap_namespace = "workspace"
    TAB_NAME = "Workspace"
    tab_key = "6"

    def __init__(
        self,
        *,
        snapshots: "WorkspaceSnapshots",
        config: "AppConfig",
        get_focus_path: Callable[[], str],
        on_open: Callable[[str], None],
        refresh_sec: int = 0,
        get_loop: Callable[[], object | None] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(
            empty_state=[
                Segment("  No repositories in this workspace"),
                Segment("list them under [workspace] repos in the config file"),
            ],
            id=id,
            header=SectionRule("Workspace"),
        )
        self._snapshots = snapshots
        self._config = config
        self._get_focus_path = get_focus_path
        self._on_open = on_open
        self._refresh_sec = refresh_sec
        self._get_loop = get_loop
        self._timer_id: int | None = None
        #: True while a probe is in flight, so the timer cannot pile them up.
        self._probing = False
        self._nerd_icons = resolve_nerd_icons(config.icons)
        self._states: list["WorkspaceRepoState"] = []
        self._rows: list[WorkspaceRow] = []
        self._folded: set[str] = set()
        #: Names already seeded into ``_folded``; a repo is folded at most once.
        self._known: set[str] = set()

    # ---- lifecycle ----------------------------------------------------

    def mount(self) -> None:
        super().mount()
        self.loading = True
        self._start_timer()
        self.refresh()

    def unmount(self) -> None:
        self._stop_timer()
        super().unmount()

    def _start_timer(self) -> None:
        """Refresh on the configured interval while this panel is on screen."""
        interval = self._refresh_sec
        if interval <= 0 or self._get_loop is None or self._timer_id is not None:
            return
        loop = self._get_loop()
        add_interval = getattr(loop, "add_interval", None)
        if callable(add_interval):
            self._timer_id = add_interval(interval, self._on_timer)

    def _stop_timer(self) -> None:
        """Remove the interval; the handle is cleared even if the loop is gone."""
        timer_id, self._timer_id = self._timer_id, None
        if timer_id is None or self._get_loop is None:
            return
        loop = self._get_loop()
        remove_interval = getattr(loop, "remove_interval", None)
        if callable(remove_interval):
            remove_interval(timer_id)

    def _on_timer(self) -> None:
        """Interval callback: cheap, so the probe stays on a worker."""
        if self._probing or not self.is_mounted():
            return
        self.refresh()

    def resize(self, size: tuple[int, int]) -> None:
        """Re-lay the row budget for the new height, without a probe.

        ``OptionList.resize`` refreshes for every non-lazy panel, which here
        would run one ``git status`` per repository on every window resize —
        including resizes of the hidden tab this panel is not even showing.
        """
        if size == self._size:
            return
        self._size = size
        self._sync_chrome_bands()
        if self._states:
            self._rebuild(self._cursor_identity())

    def refresh(self) -> None:
        """Re-read every member's status on a worker.

        Single-flight: the tab is mounted and refreshed by the tab view on the
        same keypress, and a second probe would double the subprocess count for
        a result the first one already produces.
        """
        if self._probing:
            return
        # Skeleton only before the first paint: a periodic refresh that blanked
        # the list every few seconds would be worse than a stale row.
        self.loading = not self._rows
        self._probing = True
        run_async(
            self._snapshots.probe,
            self._apply_states,
            on_failure=self._probe_failed,
            label="Workspace",
        )

    def _probe_failed(self, exc: BaseException) -> None:
        """Report a failed probe and let the next one try again.

        Without resetting ``_probing`` a single failure would stop every later
        refresh, leaving the skeleton up for the rest of the session.
        """
        self._probing = False
        self.loading = False
        show_toast(
            f"Workspace refresh failed: {exc}" if str(exc) else "Workspace refresh failed",
            duration=3.0,
            kind=FeedbackKind.ERROR,
        )

    # ---- data ---------------------------------------------------------

    def _apply_states(self, states: list["WorkspaceRepoState"]) -> None:
        """Publish a finished probe, keeping the cursor on the same row."""
        self._probing = False
        if not self.is_mounted():
            return
        anchor = self._cursor_identity()
        self._states = states
        self._folded |= initial_folded(
            [state for state in states if state.name not in self._known]
        )
        self._known = {state.name for state in states}
        self._rebuild(anchor)
        self.loading = False

    def _rebuild(self, anchor: tuple[str, str]) -> None:
        """Recompute rows for the current height, then restore *anchor*."""
        rows = build_workspace_rows(
            self._states,
            self._folded,
            max(1, self.visible_row_count),
            self._get_focus_path(),
        )
        self._rows = rows
        # Content strings exist for the counter and for filtering, not painting.
        self.set_content([row.identity()[0] + " " + row.rel for row in rows])
        self._restore_cursor(anchor)
        # The rebuild can change which file sits under the cursor, and the side
        # preview is driven by this event; ``OptionList`` only emits it on moves.
        # Only while this page is the one being painted: a hidden tab emitting
        # would hand the preview to whichever panel is actually on screen.
        if self.is_mounted() and is_on_visible_paint_path(self):
            self.emit(EVT_SELECTION_CHANGED)

    def _restore_cursor(self, anchor: tuple[str, str]) -> None:
        """Put the cursor back on the row it was on before the rebuild.

        ``set_content`` only clamps the index, so a repo whose rows changed
        length would otherwise move the cursor to an unrelated repository.
        """
        if not self._rows:
            return
        for index, row in enumerate(self._rows):
            if row.identity() == anchor:
                self.curr_no = index
                return
        for index, row in enumerate(self._rows):
            if row.kind == "repo" and row.repo_name == anchor[0]:
                self.curr_no = index
                return
        self.curr_no = min(self.curr_no, len(self._rows) - 1)

    def _row_at_cursor(self) -> WorkspaceRow | None:
        if not self._rows:
            return None
        if 0 <= self.curr_no < len(self._rows):
            return self._rows[self.curr_no]
        return None

    def _cursor_identity(self) -> tuple[str, str]:
        row = self._row_at_cursor()
        return row.identity() if row is not None else ("", "")

    def _state_for(self, row: WorkspaceRow) -> "WorkspaceRepoState | None":
        if 0 <= row.repo_index < len(self._states):
            return self._states[row.repo_index]
        return None

    # ---- actions ------------------------------------------------------

    @bind_action("next", "j", "down", desc="Navigate workspace list", tip="Navigate")
    def next_item(self, step: int = 1) -> None:
        self.next(step)

    @bind_action("previous", "k", "up", desc="Navigate workspace list", tip="Navigate")
    def previous_item(self, step: int = 1) -> None:
        self.previous(step)

    @bind_action(
        "open", "enter", desc="Open this repository's panels", tip="Open"
    )
    def open_repo(self) -> None:
        """Open the repository of the row under the cursor."""
        row = self._row_at_cursor()
        if row is None:
            return
        if not row.repo_path:
            return
        self._on_open(row.repo_path)

    @bind_action("fold", "z", desc="Fold or unfold this repository section")
    def fold(self) -> None:
        """Toggle the section the cursor sits in."""
        row = self._row_at_cursor()
        if row is None:
            return
        name = row.repo_name
        if name in self._folded:
            self._folded.discard(name)
        else:
            self._folded.add(name)
        self._rebuild((name, ""))

    @bind_action("refresh", "r", desc="Re-read every repository's status")
    def refresh_now(self) -> None:
        """Force a probe now, bypassing the timer."""
        self.refresh()

    @bind_action(
        "needs_open", "u", "U", "P", "F", "B", "I",
        desc="Ask for the repository to be opened first",
    )
    def needs_open(self) -> None:
        """Refuse an app-level write key that would hit the open repo, not this row.

        ``u``/``P``/``F`` and friends act on the session's repository. On this
        page the cursor usually sits on a different one, so the key would edit
        a repository the user is not looking at.
        """
        show_toast(
            "Press Enter to open that repository first",
            duration=2.0,
            kind=FeedbackKind.WARNING,
        )

    # ---- painting -----------------------------------------------------

    def _header_detail(self, total: int) -> str | None:
        """``4 repos · 3 dirty · 5/22`` — the counter the rule carries."""
        repos = len(self._states)
        if not repos:
            return None
        dirty = sum(
            1 for state in self._states if state.state == "ok" and state.dirty
        )
        position = f"{min(self.curr_no + 1, total)}/{total}" if total else "0/0"
        return f"{repos} repos · {dirty} dirty · {position}"

    def describe_row(
        self,
        idx: int,
        is_cursor: bool,
        *,
        item_idx: int | None = None,
        sub_row: int = 0,
    ) -> tuple[list[Segment], list[Segment] | None, list[Segment]]:
        if not 0 <= idx < len(self._rows):
            return ([], None, [])
        row = self._rows[idx]
        primary = self.presentation_fg("primary")
        cursor_flags = palette.STYLE_BOLD if is_cursor else 0

        right = self._right_segments(row)
        # Below COMPACT the repo summary goes first: the branch and the counts
        # already say most of it. Below NARROW every right-hand column goes.
        if self._size[0] < NARROW_COLS or (
            self._size[0] < COMPACT_COLS and row.kind == "repo"
        ):
            right = []

        left = self._left_lanes(row, primary, cursor_flags)
        main = self._main_segments(row, primary, cursor_flags)
        if row.kind == "file":
            right_w = sum(wcswidth(segment.text) for segment in right)
            main = self._truncate_path(main, right_w)

        self._band_cursor_row(left, is_cursor)
        return left, main, right

    def _left_lanes(
        self,
        row: WorkspaceRow,
        primary: tuple[int, int, int],
        cursor_flags: int,
    ) -> list[Segment]:
        """The four prefix cells every row shares, so names line up."""
        if row.kind == "repo":
            marker = "● " if row.focused else "  "
            status = [
                Segment(
                    marker,
                    fg=THEME.fg_success if row.focused else primary,
                    style_flags=cursor_flags,
                )
            ]
            arrow = "▶" if row.collapsed else "▼"
            icon = [
                Segment(" ", fg=primary, style_flags=cursor_flags),
                Segment(arrow, fg=THEME.fg_accent, style_flags=cursor_flags),
            ]
        elif row.kind == "hidden":
            status = [Segment("  ", fg=primary, style_flags=cursor_flags)]
            icon = [Segment(" …", fg=primary, style_flags=cursor_flags)]
        else:
            status = [
                Segment(
                    row.xy[0] if row.xy else " ",
                    fg=status_fg(row.xy, 0),
                    style_flags=cursor_flags,
                ),
                Segment(
                    row.xy[1] if len(row.xy) > 1 else " ",
                    fg=status_fg(row.xy, 1),
                    style_flags=cursor_flags,
                ),
            ]
            name = row.rel.rstrip("/").rsplit("/", 1)[-1] or row.rel
            glyph = resolve_icon(
                self._nerd_icons,
                adjudgment_type(name),
                is_dir=row.rel.endswith("/"),
            )
            icon = [
                Segment(" ", fg=primary, style_flags=cursor_flags),
                Segment(glyph, fg=primary, style_flags=cursor_flags),
            ]
        return status_lane(status, pad_fg=primary) + icon_lane(icon, pad_fg=primary)

    def _main_segments(
        self,
        row: WorkspaceRow,
        primary: tuple[int, int, int],
        cursor_flags: int,
    ) -> list[Segment]:
        if row.kind == "hidden":
            return [
                Segment(f"{row.hidden} more", fg=THEME.fg_muted),
                *(
                    [Segment(f"  {printable(row.hidden_summary)}", fg=THEME.fg_dim)]
                    if row.hidden_summary
                    else []
                ),
            ]
        if row.kind == "file":
            return [Segment(printable(row.rel), fg=primary, style_flags=cursor_flags)]

        name_fg = THEME.fg_accent if row.focused else primary
        segments = [
            Segment(
                printable(row.repo_name),
                fg=name_fg,
                style_flags=cursor_flags | palette.STYLE_BOLD,
            )
        ]
        state = self._state_for(row)
        if state is None or state.state != "ok":
            return segments
        segments.append(Segment(f"  {printable(state.branch)}", fg=THEME.fg_accent))
        tracking = _tracking_text(state)
        if tracking:
            segments.append(Segment(f" {tracking}", fg=THEME.fg_muted))
        marks = (
            f"{'*' if state.modified or state.conflicts else ''}"
            f"{'+' if state.staged else ''}"
            f"{'?' if state.untracked else ''}"
        )
        if marks:
            segments.append(Segment(f" {marks}", fg=THEME.fg_warning))
        return segments

    def _right_segments(self, row: WorkspaceRow) -> list[Segment]:
        if row.kind == "file":
            if not row.label:
                return []
            return [Segment(printable(row.label), fg=label_fg(row.label))]
        if row.kind == "repo":
            fg = (
                self.presentation_fg("muted")
                if row.collapsed
                else self.presentation_fg("primary")
            )
            return [Segment(printable(row.summary), fg=fg)] if row.summary else []
        return []

    def _truncate_path(self, segments: list[Segment], right_w: int) -> list[Segment]:
        """Cut a long path from the left so the file name survives.

        The framework truncates the tail, which eats the one part of a path
        that identifies the file.
        """
        if not segments:
            return segments
        available = (
            self._size[0] - SLOT_STATUS_W - SLOT_ICON_W - right_w - GAP_COLS
        )
        total = sum(wcswidth(segment.text) for segment in segments)
        if available <= 0 or total <= available:
            return segments

        head = segments[0]
        budget = available - 1  # the ellipsis
        if budget < 2:
            return []
        tail = head.text
        # Cells, not characters: a CJK path is half as many characters as the
        # columns it occupies, and trimming by length overflows the row.
        while tail and wcswidth(tail) > budget:
            tail = tail[1:]
        cut = tail.find("/")
        if 4 < cut < len(tail) - 4:
            tail = tail[cut:]
        return [
            Segment("…" + tail, fg=head.fg, style_flags=head.style_flags),
            *segments[1:],
        ]

    def preview_title(self) -> str:
        """Box title for the row under the cursor; empty when there is none."""
        row = self._row_at_cursor()
        if row is None or row.kind != "file":
            return ""
        state = self._state_for(row)
        label = row.label
        name = f"{row.repo_name}/{printable(row.rel)}"
        if state is not None and state.branch:
            name = f"{name}  {printable(state.branch)}"
        return f"{name}  {label}" if label else name

    def preview_lines(self) -> list[str]:
        """Protocol member; the diff is loaded by the preview panel instead.

        Returning the lines here would run ``git`` on the UI thread, and the
        preview panel already loads them off it.
        """
        return []

    def preview_target(self) -> tuple[str, str, str] | None:
        """``(repo_path, rel, xy)`` of the file under the cursor, or ``None``.

        Read by :class:`pigit.app_diff_preview.PreviewPanel` to load a diff for
        a repository the session has not opened.
        """
        row = self._row_at_cursor()
        if row is None or row.kind != "file" or not row.repo_path:
            return None
        return row.repo_path, row.rel, row.xy

    def get_footer_entries(self) -> list[tuple[str, str]]:
        """Hints while the overview owns the keyboard."""
        return [("z", "Fold"), ("Enter", "Open"), ("r", "Refresh"), ("?", "Help")]

    def get_help_title(self) -> str:
        return "Workspace"


def _tracking_text(state: "WorkspaceRepoState") -> str:
    """``↑2↓1`` for the tracking counts; empty when the branch tracks nothing."""
    parts = ""
    if state.ahead:
        parts += f"↑{state.ahead}"
    if state.behind:
        parts += f"↓{state.behind}"
    return parts
