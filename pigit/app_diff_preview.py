# -*- coding: utf-8 -*-
"""
Module: pigit/app_diff_preview.py
Description: Large-screen Status/Stash side panel hosting DiffViewer with async loads.
Author: Zev
Date: 2026-05-26
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from collections.abc import Callable

from pigit.termui import (
    AsyncTask,
    EVT_SELECTION_CHANGED,
    Component,
    MouseEvent,
    Surface,
    is_on_visible_paint_path,
    render_child,
    run_async,
)
from pigit.termui.types import PreviewPayload

from .app_diff import DiffSourceLoader, DiffType, DiffViewer
from .app_types import guard_or_identity

_logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .viewmodels.status import IStatusViewModel


@dataclass(frozen=True)
class _PreviewRequest:
    """Captured UI-thread selection for an async diff load.

    Status previews are keyed by worktree path (``key``), never by a list
    index that can drift when ``StatusViewModel`` refreshes.
    """

    kind: Literal["status", "stash", "workspace"]
    key: str
    title: str
    stash_ref: str | None = None
    #: Workspace previews only: the repository the file belongs to, so the
    #: load and the syntax-highlight sources are read from *that* checkout
    #: rather than from whatever repository the session happens to have open.
    repo_path: str = ""
    rel: str = ""
    xy: str = ""


#: Diff lines, the type they were produced as, and the full side sources
#: they were highlighted against.
_PreviewLoad = tuple[
    list[str],
    DiffType,
    dict[str, tuple[list[str] | None, list[str] | None]],
]


class PreviewPanel(Component):
    """Host that loads Status/Stash diffs into a full-size DiffViewer.

    Chrome is DiffViewer's own box; this panel wires selection to content via
    async ``load_diff`` / ``load_stash_diff`` with a stale-guard key.
    """

    def __init__(
        self,
        *,
        status_vm: IStatusViewModel | None = None,
        guard_async: (
            Callable[[Callable[[list[str]], None]], Callable[[list[str]], None]] | None
        ) = None,
        source_loader: DiffSourceLoader | None = None,
        get_repo_path: Callable[[], str] | None = None,
        workspace_loader: (
            Callable[[str, str, str], tuple[list[str], DiffType]] | None
        ) = None,
        x: int = 1,
        y: int = 1,
        size: tuple[int, int] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(x, y, size, id=id)
        self._status_vm = status_vm
        self._guard_async = guard_async
        self._get_repo_path = get_repo_path
        #: ``(repo_path, rel, xy) -> (lines, type)``; the overview page passes
        #: one so a preview never needs a view model for that repository.
        self._workspace_loader = workspace_loader
        self._diff_viewer = DiffViewer(
            x=1,
            y=1,
            id="preview_diff",
            word_diff=True,
            source_loader=source_loader,
        )
        self._unsubs: list[Callable[[], None]] = []
        self._load_task: AsyncTask[_PreviewLoad] | None = None
        self._request: _PreviewRequest | None = None

    def mount(self) -> None:
        """Activate the inner diff viewer and subscribe to selection changes."""
        super().mount()
        self._diff_viewer.mount()
        self._unsubs.append(self.subscribe(EVT_SELECTION_CHANGED, self._on_selection))

    def unmount(self) -> None:
        """Cancel loads, unsubscribe, and unmount the inner diff viewer."""
        self._cancel_load()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._diff_viewer.unmount()
        super().unmount()

    def set_vm(self, vm: IStatusViewModel | None) -> None:
        """Retarget this panel to a new Status ViewModel (repo session switch).

        Selection subscription stays on the EventBus; only the VM pointer changes.
        Cancels in-flight loads and clears stale preview content.
        """
        self._cancel_load()
        self._request = None
        self._status_vm = vm
        if self.is_mounted():
            self.clear()

    def _on_selection(self, *, active: Component | None = None, **_) -> bool:
        """Start an async diff load for the active PreviewPayload panel.

        Identical re-emissions (same file / stash selected again) keep the
        current preview — cancel+reload would clear and flicker with no change.
        Disk updates still refresh via :meth:`reload`.
        """
        if not isinstance(active, PreviewPayload):
            self._cancel_load()
            self._request = None
            self.clear()
            return True

        request = self._capture_request(active)
        if request is None:
            self._cancel_load()
            self._request = None
            self.clear()
            return True

        if request == self._request:
            return True

        self._cancel_load()
        self._request = request

        self._load_task = run_async(
            lambda: self._load_lines(request),
            guard_or_identity(
                self._guard_for(request),
                lambda loaded: self._on_loaded(request, loaded),
            ),
            label="Diff preview",
        )
        return True

    def _guard_for(self, request: _PreviewRequest):
        """Session-repo guard for status/stash, none for workspace previews.

        The guard compares the open repository's token; a workspace row is not
        about the open repository, so it would drop the result for no reason.
        Those are protected by the request key instead.
        """
        return None if request.kind == "workspace" else self._guard_async

    def reload(self) -> None:
        """Re-fetch the last Status/Stash preview (observe sink).

        Workspace previews are skipped: they belong to another repository, the
        observe that drives this call does not watch it, and the captured
        status would be stale. The overview re-emits its selection after every
        probe instead.
        """
        request = self._request
        if request is None or request.kind == "workspace":
            return
        if self._status_vm is None:
            return
        if self._load_task is not None:
            self._load_task.cancel()
            self._load_task = None
        self._request = request
        self._load_task = run_async(
            lambda: self._load_lines(request),
            guard_or_identity(
                self._guard_for(request),
                lambda loaded: self._on_loaded(request, loaded),
            ),
            label="Diff preview",
        )

    def _capture_request(self, active: PreviewPayload) -> _PreviewRequest | None:
        """Snapshot selection on the UI thread before background work."""
        from .app_stash import StashPanel
        from .app_status import StatusPanel

        title = active.preview_title()
        if not title:
            return None

        if isinstance(active, StatusPanel):
            hit = active.file_at_cursor()
            if hit is None:
                return None
            file, _ = hit
            return _PreviewRequest(
                kind="status",
                key=file.get_file_str(),
                title=title,
            )

        if isinstance(active, StashPanel):
            stash = active._current_stash()
            if stash is None:
                return None
            return _PreviewRequest(
                kind="stash",
                key=stash.ref,
                title=title,
                stash_ref=stash.ref,
            )

        target_of = getattr(active, "preview_target", None)
        if callable(target_of):
            try:
                target = target_of()
            except Exception:
                _logger.exception("preview_target failed for %r", type(active))
                return None
            if target is None:
                return None
            repo_path, rel, xy = target
            return _PreviewRequest(
                kind="workspace",
                # The key decides staleness, so it has to carry the repository
                # (two checkouts share file paths) and the status (a file that
                # flips between staged and unstaged is a different diff).
                key=f"{repo_path}\0{rel}\0{xy}",
                title=title,
                repo_path=repo_path,
                rel=rel,
                xy=xy,
            )

        return None

    def _load_lines(self, request: _PreviewRequest) -> _PreviewLoad:
        """Background: load the diff, its type, and the sources it needs.

        The type is resolved with the lines, not kept on the selection: a
        staged file can turn mixed while the preview sits on it, and the
        sources must be fetched for the side actually being shown.

        The sources ride along so the install can be complete on its first
        paint: fetched after the fact, they change the multi-line mask and the
        viewer repaints, which flickers the highlighting.
        """
        if request.kind == "workspace":
            if self._workspace_loader is None:
                return [], DiffType.UNSTAGED, {}
            lines, diff_type = self._workspace_loader(
                request.repo_path, request.rel, request.xy
            )
        else:
            vm = self._status_vm
            if vm is None:
                return [], DiffType.UNSTAGED, {}
            if request.kind == "status":
                lines, diff_type = vm.load_diff_by_path(request.key)
            elif request.stash_ref is not None:
                lines, diff_type = vm.load_stash_diff(request.stash_ref), DiffType.STASH
            else:
                return [], DiffType.UNSTAGED, {}
        if not lines:
            return lines, diff_type, {}
        repo_path = request.repo_path or self._current_repo_path()
        return (
            lines,
            diff_type,
            self._diff_viewer.load_sources(
                lines, repo_path=repo_path, diff_type=diff_type
            ),
        )

    def _current_repo_path(self) -> str:
        """Repository the session has open, or ``""``."""
        return self._get_repo_path() if self._get_repo_path is not None else ""

    def _on_loaded(self, request: _PreviewRequest, loaded: _PreviewLoad) -> None:
        """Apply a completed load if the selection key is still current."""
        if not self.is_mounted() or not is_on_visible_paint_path(self):
            return
        if self._request is None or self._request.key != request.key:
            return
        lines, diff_type, sources = loaded
        if not lines:
            self.clear()
            return
        # Box title, repository and diff side are updated even when the body is
        # unchanged: two checkouts can hold identical content for one path, and
        # a stale repository would resolve the syntax sources in the wrong one.
        self.set_diff_type(diff_type)
        self._sync_repo_context(request.repo_path)
        self._diff_viewer.set_box_title(request.title)
        # The observe path reloads on every Status refresh; re-installing
        # identical content would reset the preview's scroll for nothing.
        if self._diff_viewer.is_showing(lines, diff_type):
            return
        self._diff_viewer.set_content(lines, sources=sources or None)

    def _sync_repo_context(self, repo_path: str | None = None) -> None:
        """Push a repository root into the inner viewer.

        The embedded viewer never receives EVT_GOTO, so its ``repo_path``
        (used by the source loader) must be supplied here. ``repo_path`` is the
        request's repository when it has one — a workspace row can belong to a
        checkout other than the open one.
        """
        path = repo_path if repo_path is not None else self._current_repo_path()
        # Always pushed, including "": a leftover path would resolve the next
        # file's syntax sources against the previous checkout.
        self._diff_viewer.set_repo_path(path or "")

    def _cancel_load(self) -> None:
        """Invalidate any in-flight load so its result is dropped."""
        if self._load_task is not None:
            self._load_task.cancel()
            self._load_task = None

    def set_preview(
        self, diff_lines: list[str], title: str, subtitle: str = ""
    ) -> None:
        """Load diff lines and put ``title`` / ``subtitle`` on the viewer's box."""
        label = title if not subtitle else f"{title}  {subtitle}"
        self._sync_repo_context()
        self._diff_viewer.set_box_title(label)
        self._diff_viewer.set_content(diff_lines)

    def set_diff_type(self, diff_type: DiffType) -> None:
        """Set the diff type on the inner viewer."""
        self._diff_viewer.set_diff_type(diff_type)

    def clear(self) -> None:
        """Clear the inner viewer."""
        self._diff_viewer.set_box_title("")
        self._diff_viewer.set_content([])

    def reset(self) -> None:
        """Drop the pending request as well as the content.

        Hiding the preview and showing it again must reload: the request is
        compared by value, so a kept one would suppress the reload and leave
        the panel blank.
        """
        self._cancel_load()
        self._request = None
        self.clear()

    def resize(self, size: tuple[int, int]) -> None:
        """Give the inner DiffViewer the full preview size."""
        self._size = size
        self._diff_viewer.x = 1
        self._diff_viewer.y = 1
        self._diff_viewer.resize(size)

    def scroll_down(self, step: int = 1) -> None:
        """Scroll the inner diff viewer down."""
        self._diff_viewer.scroll_down(step)

    def scroll_up(self, step: int = 1) -> None:
        """Scroll the inner diff viewer up."""
        self._diff_viewer.scroll_up(step)

    def handle_mouse(self, event: MouseEvent) -> bool:
        """Wheel-scroll the inner diff; clicks are ignored (preview is not focused)."""
        return self._diff_viewer.handle_mouse(event)

    def paint(self, surface: Surface) -> None:
        render_child(self._diff_viewer, surface, "PreviewPanel")
