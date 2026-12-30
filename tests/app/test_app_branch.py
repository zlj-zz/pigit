# -*- coding: utf-8 -*-
"""
Module: tests/app/test_app_branch.py
Description: Tests for BranchPanel row rendering, including upstream tracking.
Author: Zev
Date: 2026-08-18
"""

from __future__ import annotations

from unittest.mock import Mock, patch

from pigit.app_branch import BranchPanel
from pigit.git.model import Branch
from pigit.termui import FeedbackKind
from pigit.termui.reactive import Signal
from pigit.termui.surface import Surface
from pigit.termui.wcwidth_table import wcswidth
from pigit.viewmodels.base import ActionResult
from pigit.viewmodels.branch import IBranchViewModel


def _panel_with(branches: list[Branch]) -> BranchPanel:
    vm = Mock(spec=IBranchViewModel)
    vm.items = Signal(branches)
    vm.load_error = Signal(None)
    panel = BranchPanel(
        get_git=lambda: Mock(bisect_status=Mock(return_value=None)), vm=vm
    )
    panel.branches = branches
    panel._recompute_meta_width()  # the app does this in _on_items_changed
    panel.content = [b.name for b in branches]
    return panel


def test_a_same_named_upstream_is_a_mark_not_a_name():
    panel = _panel_with(
        [Branch("bug-fix", "0", "0", True, upstream_name="origin/bug-fix")]
    )
    _left, _main, right = panel.describe_row(0, is_cursor=False)
    text = "".join(seg.text for seg in right)
    assert BranchPanel.UPSTREAM_MARK in text
    assert "origin/bug-fix" not in text


def test_a_differently_named_upstream_keeps_its_name():
    panel = _panel_with(
        [Branch("bug-fix", "0", "0", True, upstream_name="origin/main")]
    )
    _left, _main, right = panel.describe_row(0, is_cursor=False)
    text = "".join(seg.text for seg in right)
    assert "origin/main" in text


def test_a_long_differently_named_upstream_is_cut_to_its_cap():
    name = "origin/" + "feature/" * 6 + "customer-level-sync"
    panel = _panel_with([Branch("bug-fix", "0", "0", True, upstream_name=name)])
    _left, _main, right = panel.describe_row(0, is_cursor=False)
    text = "".join(seg.text for seg in right)
    label = panel._upstream_label(panel.branches[0])
    assert label.startswith("origin/")
    assert label.endswith("\u2026")
    assert text.startswith(label)
    assert wcswidth(label) == BranchPanel.MAX_UPSTREAM_W


# A long same-named upstream no longer widens the metadata block, so the
# branch name keeps the row.
def test_the_metadata_block_stays_narrow_with_long_names():
    panel = _panel_with(
        [
            Branch(
                "feature/zev/customer-level-sync",
                "0",
                "0",
                True,
                upstream_name="origin/feature/zev/customer-level-sync",
            )
        ]
    )

    assert panel._max_right_w < 20


def test_describe_row_omits_upstream_when_unset():
    panel = _panel_with([Branch("bug-fix", "?", "?", True)])
    _left, _main, right = panel.describe_row(0, is_cursor=False)
    text = "".join(seg.text for seg in right)
    assert "origin/" not in text


def test_describe_row_colors_local_vs_remote():
    from pigit.app_theme import THEME
    from pigit.termui.theme import get_theme, set_theme

    prev = get_theme()
    set_theme(THEME)
    try:
        panel = _panel_with(
            [
                Branch("main", "0", "0", True),
                Branch("feature", "0", "0", False),
                Branch("origin/main", "?", "?", False, is_remote=True),
            ]
        )
        head_left, _, _ = panel.describe_row(0, is_cursor=False)
        local_left, _, _ = panel.describe_row(1, is_cursor=False)
        remote_left, _, _ = panel.describe_row(2, is_cursor=False)
        assert head_left[0].fg == THEME.fg_local_branch
        assert local_left[0].fg == THEME.fg_primary
        assert remote_left[0].fg == THEME.fg_remote_branch
    finally:
        set_theme(prev)


# ── The current branch is marked in text, not only in colour ──
#
# HEAD and a plain local branch rendered identical text; only the foreground
# colour told them apart, which leaves colour-blind users, NO_COLOR users and
# low-contrast terminals unable to see which branch they are on.


def _row_text(panel: BranchPanel, idx: int) -> str:
    left, main, right = panel.describe_row(idx, is_cursor=False)
    return "".join(seg.text for seg in left + (main or []) + right)


def _prefix(panel: BranchPanel, idx: int) -> tuple[str, str]:
    """The status lane's mark and the name, which are separate lanes now."""
    left, main, _right = panel.describe_row(idx, is_cursor=False)
    return left[0].text, main[0].text


def test_the_current_branch_carries_a_marker():
    panel = _panel_with([Branch("dev", "0", "0", True)])
    mark, name = _prefix(panel, 0)
    assert mark == "*"
    assert name == "dev"


def test_other_branches_have_no_marker():
    panel = _panel_with(
        [Branch("dev", "0", "0", True), Branch("feature", "0", "0", False)]
    )
    mark, name = _prefix(panel, 1)
    assert mark != "*"
    assert name == "feature"


def test_the_marker_does_not_shift_the_name_column():
    panel = _panel_with(
        [Branch("dev", "0", "0", True), Branch("feature", "0", "0", False)]
    )
    marked = _row_text(panel, 0)
    plain = _row_text(panel, 1)
    assert marked.index("dev") == plain.index("feature")


def test_the_same_branch_reads_differently_as_head_and_as_not():
    """The point of the marker, stated so it can fail: hold everything but
    ``is_head`` constant. Comparing rows that already differ by name would
    prove nothing — those differ with or without a marker.

    ``_row_text`` concatenates ``.text`` only, so this is the row as it reads
    with every colour discarded.
    """
    as_head = _panel_with([Branch("dev", "0", "0", True)])
    as_plain = _panel_with([Branch("dev", "0", "0", False)])

    assert _row_text(as_head, 0) != _row_text(as_plain, 0)


# ── Tip dates ──


def test_the_branch_row_shows_its_tip_date():
    import time

    panel = _panel_with([Branch("dev", "0", "0", True, committed_at=int(time.time()))])
    assert "0s ago" in _row_text(panel, 0)


def test_a_remote_branch_shows_its_date_too():
    """Remote rows have no upstream line, but they are sorted by this same
    date — so they need it shown at least as much as local ones do."""
    import time

    panel = _panel_with(
        [
            Branch(
                "origin/main",
                "0",
                "0",
                False,
                is_remote=True,
                committed_at=int(time.time()),
            )
        ]
    )
    assert "0s ago" in _row_text(panel, 0)


def test_an_unknown_date_renders_nothing():
    """relative_time(0) is not "a long time ago" — it computes weeks since
    the epoch, which would render as a huge bogus age."""
    panel = _panel_with([Branch("dev", "0", "0", True, committed_at=0)])
    text = _row_text(panel, 0)
    assert "ago" not in text


def test_the_marker_and_the_date_coexist():
    import time

    panel = _panel_with([Branch("dev", "0", "0", True, committed_at=int(time.time()))])
    mark, name = _prefix(panel, 0)
    assert (mark, name) == ("*", "dev")
    assert "ago" in _row_text(panel, 0)


def test_checkout_on_a_remote_row_creates_the_local_branch_it_tracks():
    """The local name comes from the row, but the create is handed the whole
    remote-tracking ref: two remotes can carry the same branch name, and only
    the ref the user pointed at says which one they meant."""
    panel = _panel_with([Branch("origin/feature-x", "0", "0", False, is_remote=True)])

    with patch("pigit.app_branch.run_with_spinner") as spinner:
        panel.checkout()
        work = spinner.call_args.args[0]
        work()

    panel._vm.create_branch.assert_called_once_with("feature-x", "origin/feature-x")


def test_a_branch_that_already_exists_warns_rather_than_errors():
    """The create decides there was nothing to do. That is not a failure, so
    it must not land in the error channel."""
    panel = _panel_with([Branch("origin/feature-x", "0", "0", False, is_remote=True)])
    already = ActionResult(
        success=False, warning=True, message="feature-x already exists"
    )

    with (
        patch("pigit.app_branch.run_with_spinner") as spinner,
        patch("pigit.app_theme.show_toast") as toast,
    ):
        panel.checkout()
        done = spinner.call_args.args[1]
        done(already)

    assert toast.call_args.kwargs.get("kind") is FeedbackKind.WARNING
    assert "already exists" in toast.call_args.args[0]


def test_copy_name_copies_the_selected_branch():
    panel = _panel_with(
        [Branch("main", "0", "0", True), Branch("feature/x", "0", "0", False)]
    )
    panel.curr_no = 1
    copied: list[str] = []
    with (
        patch(
            "pigit.app_branch.copy_to_clipboard",
            side_effect=lambda text: copied.append(text) or True,
        ),
        patch(
            "pigit.app_branch.run_async",
            side_effect=lambda work, done, **_kw: done(work()),
        ),
        patch("pigit.app_branch.show_toast") as toast,
    ):
        panel.copy_name()

    assert copied == ["feature/x"]
    assert "feature/x" in toast.call_args.args[0]


def test_copy_name_without_branches_does_nothing():
    panel = _panel_with([])
    with (
        patch("pigit.app_branch.copy_to_clipboard") as copy,
        patch("pigit.app_branch.run_async"),
    ):
        panel.copy_name()

    assert copy.call_count == 0


def test_copy_name_is_bound_to_shift_y():
    """`Y` is the copy key on Status and Commit too."""
    from pigit.termui.bindings import collect_action_bindings

    keys = {b.action: b.keys for b in collect_action_bindings(BranchPanel)}
    assert keys["copy_name"] == ("Y",)


# ---- merge direction ----


def _merge_request(panel: BranchPanel) -> list[dict]:
    """Capture the ``action_requested`` events the panel emits."""
    emitted: list[dict] = []
    panel.emit = lambda _action, **data: emitted.append(data)  # type: ignore[method-assign]
    return emitted


def test_m_brings_the_selected_branch_into_the_current_one():
    panel = _panel_with(
        [Branch("main", "0", "0", True), Branch("feature", "0", "0", False)]
    )
    panel.curr_no = 1
    panel._vm.current_branch.return_value = "main"
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    panel.merge_from()

    assert emitted == [
        {"cmd": "merge", "source": "feature", "target": "main", "back": "main"}
    ]


def test_m_can_bring_a_remote_branch_in():
    """A remote ref is legal as a source: merging ``origin/main`` in is the
    point of the key, while merging *into* a remote ref is not."""
    panel = _panel_with(
        [
            Branch("main", "0", "0", True),
            Branch("origin/topic", "0", "0", False, is_remote=True),
        ]
    )
    panel.curr_no = 1
    panel._vm.current_branch.return_value = "main"
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    panel.merge_from()

    assert emitted[0]["source"] == "origin/topic"


def test_m_on_the_current_branch_warns_instead_of_merging():
    panel = _panel_with([Branch("main", "0", "0", True)])
    panel._vm.current_branch.return_value = "main"
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    with patch("pigit.app_branch.show_toast") as toast:
        panel.merge_from()

    assert emitted == []
    assert "Already on this branch" in toast.call_args[0][0]


def test_shift_m_moves_the_current_branch_into_the_selected_one():
    panel = _panel_with(
        [Branch("main", "0", "0", True), Branch("feature", "0", "0", False)]
    )
    panel.curr_no = 1
    panel._vm.current_branch.return_value = "main"
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    panel.merge()

    assert emitted == [
        {"cmd": "merge", "source": "main", "target": "feature", "back": "main"}
    ]


def test_shift_m_still_refuses_a_remote_target():
    panel = _panel_with(
        [
            Branch("main", "0", "0", True),
            Branch("origin/topic", "0", "0", False, is_remote=True),
        ]
    )
    panel.curr_no = 1
    panel._vm.current_branch.return_value = "main"
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    with patch("pigit.app_branch.show_toast"):
        panel.merge()

    assert emitted == []


def test_m_on_a_detached_head_warns_instead_of_merging():
    """With no current branch the target would be empty, and the failing
    checkout would be repaired by switching to the branch being merged *from*."""
    panel = _panel_with([Branch("feature", "0", "0", False)])
    panel._vm.current_branch.return_value = ""
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    with patch("pigit.app_branch.show_toast") as toast:
        panel.merge_from()

    assert emitted == []
    assert "Detached HEAD" in toast.call_args[0][0]


def test_shift_m_on_a_detached_head_warns_too():
    panel = _panel_with([Branch("feature", "0", "0", False)])
    panel._vm.current_branch.return_value = ""
    panel._vm.can_merge.return_value = (True, "")
    emitted = _merge_request(panel)

    with patch("pigit.app_branch.show_toast") as toast:
        panel.merge()

    assert emitted == []
    assert "Detached HEAD" in toast.call_args[0][0]


# ── A narrow row cuts the branch name in the middle ──


def test_a_narrow_row_keeps_the_head_and_the_tail_of_a_branch_name():
    panel = _panel_with([Branch("feature/zev/customer-level-sync", "0", "0", True)])
    surface = Surface(24, 1)
    left, main, right = panel.describe_row(0, is_cursor=False)
    panel._draw_row_layout(surface, 0, left, main, right)

    line = surface.lines()[0]
    assert "feature" in line
    assert "sync" in line
    assert "…" in line
    assert wcswidth(line) <= 24


def test_truncation_fits_every_width_from_one_to_the_full_name():
    panel = _panel_with([Branch("x", "0", "0", True)])
    name = "feature/zev/customer-level-sync"

    for max_width in range(1, wcswidth(name) + 2):
        cut = panel._truncate_text(name, max_width)
        assert wcswidth(cut) <= max_width
        if max_width >= wcswidth(name):
            assert cut == name
        else:
            assert "…" in cut
