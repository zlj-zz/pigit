# -*- coding: utf-8 -*-
"""
Module: tests/app/test_commit_expand_graph_align.py
Description: Expanded commit rows keep graph rails column-aligned with COMMIT.
Author: Zev
Date: 2026-08-26
"""

from __future__ import annotations

from unittest.mock import Mock

from pigit.app_commit import CommitPanel
from pigit.app_types import GraphRow
from pigit.git.model import Commit
from pigit.termui.reactive import Signal
from pigit.termui.wcwidth_table import wcswidth
from pigit.viewmodels.commit import ICommitViewModel


def _graph_glyph_col(panel: CommitPanel, left) -> int:
    """Display column of the first graph glyph after cursor-mark painting."""
    painted = panel._with_cursor_mark(left, is_cursor=False)
    col = 0
    for seg in painted:
        if panel.GRAPH_COMMIT in seg.text or panel.GRAPH_VERTICAL in seg.text:
            return col
        col += wcswidth(seg.text)
    raise AssertionError("no graph glyph in left segments")


def test_expanded_sub_rows_align_rails_with_commit_row():
    """Sub-rows must use the same one-column GRAPH_PAD as COMMIT rows so
    ``│`` stacks under ``◉`` after OptionList prepends the cursor mark.
    """
    commit = Commit(
        "deadbeefaaaa",
        "merge commit",
        "A",
        0,
        "pushed",
        "",
        [],
        parents=["aaa", "bbb"],
    )
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = [
        GraphRow(
            lanes_before=[],
            commit_lane=0,
            lanes_after=["deadbeefaaaa"],
        )
    ]
    panel = CommitPanel(vm=vm)
    panel.commits = [commit]
    panel._expanded = True
    lines, starts = panel._build_expanded()
    panel.set_content(lines)
    panel.set_item_starts(starts)

    commit_row = starts[0]
    author_row = commit_row + 2  # COMMIT, MERGE, AUTHOR
    left_c, _, _ = panel.describe_row(commit_row, is_cursor=True, item_idx=0, sub_row=0)
    left_a, _, _ = panel.describe_row(
        author_row, is_cursor=False, item_idx=0, sub_row=2
    )
    assert left_c[0].text == CommitPanel.GRAPH_PAD
    assert left_a[0].text == CommitPanel.GRAPH_PAD
    assert _graph_glyph_col(panel, left_c) == _graph_glyph_col(panel, left_a)


def test_expanded_long_message_reads_row_by_row():
    """z 展开长 message：j 逐行下滚读完 body（视口跟随），跨入下一个 commit；
    body 内移动不改变选中 commit（curr_no 语义不变）。
    """
    body_lines = [f"body line {i}" for i in range(12)]
    commit_a = Commit("a" * 12, "subject a", "A", 0, "", "", [])
    commit_b = Commit("b" * 12, "subject b", "B", 0, "", "", [])
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = []
    vm.get_commit_bodies.return_value = {
        commit_a.sha: "subject a\n\n" + "\n".join(body_lines)
    }
    panel = CommitPanel(vm=vm)
    panel.commits = [commit_a, commit_b]
    panel._expanded = True
    panel.resize(
        (80, 6)
    )  # viewport first: resize on an unmounted lazy panel wipes content
    panel._ensure_bodies_near(0)
    panel._rebuild_rows()

    # commit_a spans COMMIT+AUTHOR+DATE+BLANK+12 body lines+TAIL = 17 rows.
    assert panel._item_starts == [0, 17]

    panel.curr_no = 0
    panel._cursor_sub = 0
    panel._scroll_into_view()

    # j walks row by row through AUTHOR/DATE/BLANK/12 body lines/TAIL while
    # the selected commit stays put.
    for step in range(16):
        panel.next()
        assert panel.curr_no == 0
        assert panel.cursor_row() == 1 + step

    # One more step enters the next commit at its first sub-row.
    panel.next()
    assert (panel.curr_no, panel._cursor_sub) == (1, 0)

    # The viewport followed so the tail of the message was actually reachable.
    assert panel._r_start == 17 - panel.visible_row_count + 1


def _expanded_author_row_text(commit: Commit) -> str:
    """Text of the expanded AUTHOR sub-row for a single non-merge commit."""
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = [
        GraphRow(
            lanes_before=[],
            commit_lane=0,
            lanes_after=[commit.sha],
        )
    ]
    panel = CommitPanel(vm=vm)
    panel.commits = [commit]
    panel._expanded = True
    lines, starts = panel._build_expanded()
    panel.set_content(lines)
    panel.set_item_starts(starts)

    left, mid, right = panel.describe_row(
        starts[0] + 1,  # COMMIT, AUTHOR (no merge row)
        is_cursor=False,
        item_idx=0,
        sub_row=1,
    )
    return "".join(seg.text for seg in [*left, *(mid or ()), *right])


def test_expanded_author_row_shows_email():
    commit = Commit(
        "deadbeef",
        "msg",
        "Zev",
        0,
        "pushed",
        "",
        [],
        author_email="zev@example.com",
    )
    assert "Author: Zev <zev@example.com>" in _expanded_author_row_text(commit)


def test_expanded_author_row_omits_absent_email():
    commit = Commit("deadbeef", "msg", "Zev", 0, "pushed", "", [])
    text = _expanded_author_row_text(commit)
    assert "Author: Zev" in text
    assert "<" not in text


def test_bodies_are_fetched_for_the_window_only_and_cached():
    """Expanded mode reads a bounded neighbourhood, never the whole history."""
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(200)]
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = []
    # A successful batch answers every sha it was asked for.
    vm.get_commit_bodies.side_effect = lambda shas: {
        sha: "subject\n\nbody" for sha in shas
    }
    panel = CommitPanel(vm=vm)
    panel.commits = commits

    assert panel._ensure_bodies_near(100) is True
    wanted = vm.get_commit_bodies.call_args[0][0]
    assert len(wanted) == 2 * panel.BODY_WINDOW + 1
    assert commits[100].sha in wanted and commits[0].sha not in wanted

    # Second call is a no-op: everything in the window is cached, no git call.
    vm.get_commit_bodies.reset_mock()
    assert panel._ensure_bodies_near(100) is False
    vm.get_commit_bodies.assert_not_called()

    # Painting never runs git, even for an uncached commit.
    assert panel._body_lines(commits[0]) == []
    vm.get_commit_bodies.assert_not_called()


def test_body_cache_is_bounded():
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(20)]
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = []
    vm.get_commit_bodies.side_effect = lambda shas: {
        sha: "subject\n\nbody" for sha in shas
    }
    panel = CommitPanel(vm=vm)
    panel.commits = commits
    panel.BODY_CACHE_MAX = 5

    panel._ensure_bodies_near(0)
    assert len(panel._body_lines_cache) <= 5


def _panel_with(vm: Mock) -> CommitPanel:
    panel = CommitPanel(vm=vm)
    panel.mount()
    return panel


def _vm_for(commits: list[Commit]) -> Mock:
    vm = Mock(spec=ICommitViewModel)
    vm.items = Signal([])
    vm.load_error = Signal(None)
    vm.remotes = ()
    vm.graph_rows = []
    return vm


def test_streamed_batches_match_a_single_load():
    """Appending batches must land in the same state as one full list."""
    commits = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]
    streamed = _panel_with(_vm_for(commits))
    full = _panel_with(_vm_for(commits))

    streamed._vm.items.set(commits[:2])
    streamed._vm.items.set(commits[:5])
    streamed._vm.items.set(commits)
    full._vm.items.set(commits)

    assert [c.sha for c in streamed.commits] == [c.sha for c in full.commits]
    assert streamed.content == full.content
    assert streamed._item_starts == full._item_starts


def test_appending_a_batch_keeps_cursor_and_sub_row():
    """A batch lands below the reader: neither the cursor nor its sub-row moves."""
    commits = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]
    panel = _panel_with(_vm_for(commits))
    panel._vm.items.set(commits[:3])
    panel._expanded = True
    panel._rebuild_rows()
    panel.curr_no = 2
    panel._cursor_sub = 2  # somewhere inside the third commit's rows

    panel._vm.items.set(commits)  # a streamed batch arrives

    assert panel.curr_no == 2
    assert panel._cursor_sub == 2
    assert len(panel.commits) == 6
    # Rows of the already-shown commits are untouched.
    assert panel._item_starts[:3] == [0, 4, 8]


def test_failed_body_batch_is_not_cached():
    """A failed read must be retried, not remembered as an empty body."""
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(3)]
    vm = _vm_for(commits)
    vm.get_commit_bodies.return_value = {}  # the batch read failed
    panel = CommitPanel(vm=vm)
    panel.commits = commits

    assert panel._ensure_bodies_near(0) is False
    assert panel._body_lines_cache == {}


def test_mount_replays_items_gathered_while_unmounted():
    """Signals only fire on change: mount must replay the current items."""
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(3)]
    vm = _vm_for(commits)
    panel = CommitPanel(vm=vm)
    vm.items.set(commits)  # a stream lands while the panel is unmounted

    panel.mount()

    assert [c.sha for c in panel.commits] == [c.sha for c in commits]
    # The replay is what shows the rows now; the read is still started, since
    # an unmounted panel is not refreshed by anything else.
    vm.refresh.assert_called_once()


def test_a_partial_body_batch_leaves_the_missing_sha_uncached():
    """Shas git left out of a batch are asked for again, not cached as empty."""
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(3)]
    vm = _vm_for(commits)
    vm.get_commit_bodies.return_value = {commits[0].sha: "s0\n\nbody line"}
    panel = CommitPanel(vm=vm)
    panel.commits = commits

    assert panel._ensure_bodies_near(0) is True

    assert list(panel._body_lines_cache) == [commits[0].sha]
    assert panel._body_lines_cache[commits[0].sha] == ["body line"]
    panel._ensure_bodies_near(0)
    assert vm.get_commit_bodies.call_args[0][0] == [
        commits[1].sha,
        commits[2].sha,
    ]


def test_a_body_top_up_keeps_the_cursor_on_its_sub_row():
    """Bodies arriving under the cursor must not jump it back to the commit."""
    commits = [Commit(f"{i:012x}", f"s{i}", "A", i, "", "", []) for i in range(3)]
    vm = _vm_for(commits)
    vm.get_commit_bodies.side_effect = [
        {},
        {commits[1].sha: "s1\n\nbody line"},
    ]
    panel = _panel_with(vm)
    panel.commits = commits
    panel._expanded = True
    panel._rebuild_rows()
    panel.curr_no = 1
    panel._cursor_sub = 3

    panel._load_bodies_after_move()

    assert panel.curr_no == 1
    assert panel._cursor_sub == 3


def test_switching_repo_drops_the_previous_repo_rows():
    """Session switch: old commits must leave the screen and the actions."""
    old = [Commit(f"{i:012x}", f"old {i}", "A", i, "", "", []) for i in range(3)]
    panel = _panel_with(_vm_for(old))
    panel._vm.items.set(old)
    panel.curr_no = 1
    new_vm = _vm_for([])

    panel.set_vm(new_vm)

    assert panel.commits == []
    assert panel.content == []
    assert panel.curr_no == 0
    assert panel._body_lines_cache == {}
    assert panel._row_cache == []
    events: list = []
    panel.emit = lambda *args, **kwargs: events.append(args)
    panel.cherry_pick()
    assert events == []


def test_a_streamed_refresh_keeps_the_cursor_on_its_commit():
    """A refresh delivers fresh objects in batches: the cursor must follow its
    commit instead of being clamped to the end of the first batch."""
    commits = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]
    panel = _panel_with(_vm_for(commits))
    panel._vm.items.set(commits)
    panel.curr_no = 4
    reborn = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]

    panel._vm.items.set(reborn[:2])  # first batch: the cursor's commit is absent
    panel._vm.items.set(reborn)  # the rest lands

    assert panel.commits[panel.curr_no].sha == commits[4].sha


def test_a_moved_cursor_is_not_pulled_back_by_a_late_batch():
    """The anchor only serves the reader who stayed put while the batch loaded."""
    commits = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]
    panel = _panel_with(_vm_for(commits))
    panel._vm.items.set(commits)
    panel.curr_no = 4
    reborn = [
        Commit(f"{i:08x}", f"msg {i}", "Zev", 1700000000 + i, "pushed", "", [])
        for i in range(6)
    ]

    panel._vm.items.set(reborn[:2])
    panel.curr_no = 0  # the reader moves on
    panel._vm.items.set(reborn)

    assert panel.curr_no == 0
