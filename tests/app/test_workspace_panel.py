"""
Module: tests/app/test_workspace_panel.py
Description: Overview panel behaviour: painting, folding, opening, refresh.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

from unittest.mock import Mock, patch

from pigit.app_row_slots import SLOT_ICON_W, SLOT_STATUS_W
from pigit.app_workspace import PATH_INDENT, WorkspacePanel
from pigit.app_workspace_rows import label_fg, status_fg
from pigit.app_theme import THEME
from pigit.config_data import AppConfig
from pigit.termui.surface import Surface
from pigit.termui.wcwidth_table import wcswidth
from pigit.workspace import WorkspaceRepoState


def _state(
    name: str,
    *,
    files: list[tuple[str, str]] | None = None,
    state: str = "ok",
    branch: str = "main",
    modified: int = 0,
    upstream: str = "",
    ahead: int | None = None,
    behind: int | None = None,
) -> WorkspaceRepoState:
    """One snapshot; the counts follow the file list when it is given."""
    files = files or []
    return WorkspaceRepoState(
        name=name,
        path=f"/work/{name}",
        state=state,
        branch=branch,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        modified=modified or len(files),
        files=files,
    )


def _dirty(name: str, count: int = 2, branch: str = "main") -> WorkspaceRepoState:
    return _state(
        name,
        files=[(" M", f"{name}/file{index}.py") for index in range(count)],
        branch=branch,
    )


def _panel(states: list[WorkspaceRepoState], **kwargs) -> WorkspacePanel:
    """Mounted panel holding *states*; the probe is stubbed out."""
    snapshots = Mock()
    snapshots.probe.return_value = states
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    options.update(kwargs)
    with patch("pigit.app_workspace.run_async"):
        panel = WorkspacePanel(**options)
        panel.mount()
    panel._apply_states(states)
    panel.resize((92, 19))
    return panel


def _painted(panel: WorkspacePanel, size: tuple[int, int] = (92, 19)) -> list[str]:
    """Paint the panel and return the lines it drew."""
    surface = Surface(*size)
    panel.paint(surface)
    return surface.lines()


# ---- painting ----


def test_paints_every_repository_and_its_files():
    panel = _panel([_dirty("api", 2), _dirty("web", 1, branch="feat/login")])

    painted = "\n".join(_painted(panel))

    assert "api" in painted
    assert "api/file0.py" in painted
    assert "web" in painted
    assert "feat/login" in painted


def test_a_file_row_indents_its_whole_prefix_under_the_repo_name():
    panel = _panel([_dirty("api", 1)])

    left_repo, _main, _right = panel.describe_row(0, False)
    left_file, _main, _right = panel.describe_row(1, False)

    assert wcswidth("".join(seg.text for seg in left_repo)) == (
        SLOT_STATUS_W + SLOT_ICON_W
    )
    # The status letters are part of the indented block, not left behind at the
    # repository's column.
    assert left_file[0].text == PATH_INDENT
    assert wcswidth("".join(seg.text for seg in left_file)) == (
        wcswidth(PATH_INDENT) + SLOT_STATUS_W + SLOT_ICON_W
    )


def test_header_counts_repos_and_dirty_ones():
    panel = _panel([_dirty("api", 1), _state("docs")])

    assert panel._header_detail(len(panel.content)) == "2 repos · 1 dirty · 1/3"


def test_a_file_row_starts_in_the_repository_name_column():
    panel = _panel([_dirty("api", 1)])

    lines = _painted(panel)

    assert lines[2].index("M") == lines[1].index("api")


def test_a_staged_file_letter_sits_one_column_before_the_name():
    panel = _panel([_state("api", files=[("M ", "api/x.py")])])

    lines = _painted(panel)

    assert lines[2].index("M") == lines[1].index("api") - 1


def test_long_paths_keep_their_file_name():
    long_rel = "api/" + "very/deep/" * 8 + "handler.py"
    panel = _panel([_state("api", files=[(" M", long_rel)], modified=1)])

    _left, main, _right = panel.describe_row(1, False)

    assert main[0].text.startswith("…")
    assert main[0].text.endswith("handler.py")


def test_an_empty_workspace_paints_without_rows():
    panel = _panel([])

    assert panel.content == []
    assert panel.describe_row(0, False) == ([], None, [])
    assert panel._header_detail(0) is None


# ---- interaction ----


def test_enter_opens_the_repository_under_the_cursor():
    on_open = Mock()
    panel = _panel([_dirty("api", 1)], on_open=on_open)

    panel.open_repo()

    on_open.assert_called_once_with("/work/api")


def test_enter_on_a_file_row_opens_its_repository():
    on_open = Mock()
    panel = _panel([_dirty("api", 2), _dirty("web", 2)], on_open=on_open)
    panel.curr_no = 3  # first file row of the second repo

    panel.open_repo()

    on_open.assert_called_once_with("/work/web")


def test_fold_hides_the_files_of_the_section_under_the_cursor():
    panel = _panel([_dirty("api", 3)])
    before = len(panel.content)

    panel.fold()

    assert len(panel.content) < before
    assert panel._rows[0].collapsed is True

    panel.fold()

    assert len(panel.content) == before


def test_fold_all_hides_every_section_then_brings_them_back():
    panel = _panel([_dirty("api", 3), _dirty("web", 2)])
    before = len(panel.content)

    panel.fold_all()

    assert [row.kind for row in panel._rows] == ["repo", "repo"]
    assert all(row.collapsed for row in panel._rows)

    panel.fold_all()

    assert len(panel.content) == before


def test_fold_all_after_folding_one_section_folds_the_rest():
    panel = _panel([_dirty("api", 3), _dirty("web", 2)])
    panel.fold()  # api is folded, web is not

    panel.fold_all()

    assert [row.kind for row in panel._rows] == ["repo", "repo"]


def test_fold_all_leaves_clean_and_unusable_sections_alone():
    panel = _panel([_dirty("api", 2), _state("docs"), _state("gone", state="missing")])

    panel.fold_all()

    assert [row.kind for row in panel._rows] == ["repo", "repo", "repo"]
    # Nothing else was folded, so the next press unfolds instead of folding.
    panel.fold_all()
    assert [row.kind for row in panel._rows][:3] == ["repo", "file", "file"]


def test_fold_all_on_an_empty_workspace_does_nothing():
    panel = _panel([])

    panel.fold_all()

    assert panel.content == []


def test_fold_all_keeps_the_cursor_on_screen():
    panel = _panel([_dirty("api", 300), _state("docs")])
    panel.fold_all()  # one row per repository
    panel.curr_no = 1  # the second repository

    panel.fold_all()  # unfold: the cursor row is now 300 rows down

    assert panel.curr_no == len(panel._rows) - 1
    assert panel._r_start > 0


def test_resizing_shorter_scrolls_the_cursor_into_view():
    panel = _panel([_dirty("api", 40)])
    panel.curr_no = 30

    panel.resize((92, 10))

    assert panel._r_start > 0


def test_app_level_write_keys_ask_for_the_repo_to_be_opened():
    """The refusal lives on the app's actions, not on this panel's keymap.

    Binding six keys here would widen Help's shared key column for every row in
    the table, and it could not cover the actions that have no key at all.
    """
    panel = _panel([_dirty("api", 1)])

    displayed = {row.keys_display for row in panel.get_executable_bindings()}

    assert "u" not in displayed
    assert "P" not in displayed
    assert {"z", "Z"} <= displayed
    assert "Enter" in displayed


# ---- refresh ----


def test_refresh_keeps_the_cursor_on_the_same_file():
    panel = _panel([_dirty("api", 3)])
    panel.curr_no = 2
    anchor = panel._cursor_identity()

    panel._apply_states([_dirty("api", 3), _dirty("web", 2)])

    assert panel._cursor_identity() == anchor


def test_refresh_moves_the_cursor_to_the_repo_row_when_the_file_is_gone():
    panel = _panel([_dirty("api", 3)])
    panel.curr_no = 3  # api/file2.py

    panel._apply_states([_state("api", files=[(" M", "api/other.py")], modified=1)])

    assert panel._rows[panel.curr_no].kind == "repo"
    assert panel._rows[panel.curr_no].repo_name == "api"


def test_a_second_probe_is_not_started_while_one_is_in_flight():
    snapshots = Mock()
    snapshots.probe.return_value = []
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    with patch("pigit.app_workspace.run_async") as run_async:
        panel = WorkspacePanel(**options)
        panel.mount()
        calls_after_mount = run_async.call_count
        panel._on_timer()  # probe still in flight

    assert run_async.call_count == calls_after_mount


def test_only_the_first_load_shows_the_skeleton():
    snapshots = Mock()
    snapshots.probe.return_value = []
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    with patch("pigit.app_workspace.run_async"):
        panel = WorkspacePanel(**options)
        panel.mount()
        assert panel.loading is True
        panel._apply_states([_dirty("api", 1)])
        panel.refresh()

    assert panel.loading is False


# ---- timer ----


def test_timer_is_installed_and_removed_with_the_panel():
    loop = Mock()
    loop.add_interval.return_value = 7
    options = {
        "snapshots": Mock(),
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
        "refresh_sec": 5,
        "get_loop": lambda: loop,
    }
    with patch("pigit.app_workspace.run_async"):
        panel = WorkspacePanel(**options)
        panel.mount()
        panel.unmount()

    loop.add_interval.assert_called_once()
    assert loop.add_interval.call_args.args[0] == 5
    loop.remove_interval.assert_called_once_with(7)


def test_no_timer_when_refresh_is_disabled():
    loop = Mock()
    options = {
        "snapshots": Mock(),
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
        "refresh_sec": 0,
        "get_loop": lambda: loop,
    }
    with patch("pigit.app_workspace.run_async"):
        panel = WorkspacePanel(**options)
        panel.mount()

    loop.add_interval.assert_not_called()


# ---- painting edge cases ----


def test_narrow_rows_drop_the_right_hand_column_but_keep_file_labels():
    panel = _panel(
        [_dirty("api", 1)],
    )

    panel.resize((92, 19))
    _left, _main, repo_right = panel.describe_row(0, False)
    _left, _main, file_right = panel.describe_row(1, False)
    assert repo_right == []  # summary gives way first
    assert [seg.text for seg in file_right] == ["Modified"]

    panel.resize((65, 19))
    _left, _main, file_right = panel.describe_row(1, False)
    assert file_right == []  # then every right-hand column


def test_a_short_terminal_keeps_every_file_row_and_scrolls():
    panel = _panel([_dirty("api", 30)])
    panel.resize((92, 8))

    assert panel._rows[1].kind == "file"
    assert sum(1 for row in panel._rows if row.kind == "file") == 30


def test_a_status_record_shorter_than_two_columns_does_not_crash():
    the_panel = _panel([_state("api", files=[("", "api/x.py")], modified=1)])

    the_panel._apply_states([_state("api", files=[("", "api/x.py")], modified=1)])

    assert the_panel.describe_row(1, False) is not None


def test_control_characters_never_reach_the_terminal():
    panel = _panel([_state("api", files=[(" M", "api/x\x1b[31m.py")], modified=1)])

    _left, main, _right = panel.describe_row(1, False)

    assert "\x1b" not in main[0].text


# ---- header and cursor edge cases ----


def test_header_is_bare_when_the_workspace_has_no_members():
    panel = _panel([])

    assert panel._header_detail(0) is None


def test_header_position_cannot_run_past_the_last_row():
    panel = _panel([_dirty("api", 1)])
    panel.curr_no = 99

    assert panel._header_detail(2).endswith("2/2")


def test_a_probe_landing_after_unmount_is_ignored():
    panel = _panel([_dirty("api", 1)])
    panel.unmount()

    panel._apply_states([_dirty("api", 5)])

    assert len(panel._rows) == 2  # one repo row + one file row, unchanged


def test_the_timer_probes_when_the_panel_is_idle():
    snapshots = Mock()
    snapshots.probe.return_value = []
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    with patch("pigit.app_workspace.run_async") as run_async:
        panel = WorkspacePanel(**options)
        panel.mount()
        panel._probing = False  # the first probe finished
        before = run_async.call_count
        panel._on_timer()

    assert run_async.call_count > before


def test_a_failed_probe_lets_the_next_one_run():
    snapshots = Mock()
    snapshots.probe.return_value = []
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    with patch("pigit.app_workspace.run_async") as run_async:
        panel = WorkspacePanel(**options)
        panel.mount()
        _work, _apply = run_async.call_args.args[:2]
        failure = run_async.call_args.kwargs["on_failure"]
        failure(RuntimeError("git exploded"))
        assert panel._probing is False  # a failure must not wedge the panel
        assert panel.loading is False
        panel.refresh()
        assert panel._probing is True  # the retry started
        panel._apply_states([_dirty("api", 1)])

    assert panel.loading is False


def test_resizing_does_not_probe_again():
    snapshots = Mock()
    snapshots.probe.return_value = []
    options = {
        "snapshots": snapshots,
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
    }
    with patch("pigit.app_workspace.run_async") as run_async:
        panel = WorkspacePanel(**options)
        panel.mount()
        panel._probing = False
        before = run_async.call_count
        panel.resize((90, 20))
        panel.resize((90, 20))  # same size again

    assert run_async.call_count == before


# ---- label and status colours ----


def test_label_colours_match_the_status_panel():
    assert label_fg("Staged") == THEME.fg_success
    assert label_fg("Untracked") == THEME.fg_info
    assert label_fg("Mixed") == THEME.fg_warning
    assert label_fg("Modified") == THEME.fg_danger
    assert label_fg("Conflict") == THEME.fg_danger
    assert label_fg("Deleted") == THEME.fg_danger
    assert label_fg("") == THEME.fg_muted


def test_status_columns_use_the_index_and_worktree_semantics():
    assert status_fg("A ", 0) == THEME.fg_success  # staged addition
    assert status_fg(" M", 1) == THEME.fg_danger  # worktree modification
    assert status_fg("??", 0) == THEME.fg_info
    assert status_fg("UU", 1) == THEME.fg_danger
    assert status_fg("R ", 0) == THEME.fg_warning
    assert status_fg("", 0) == THEME.fg_muted


# ---- regressions found in review ----


def test_a_wide_cjk_path_still_fits_the_row():
    """Truncation must count display cells: a CJK path is half as many
    characters as the columns it occupies."""
    long_rel = "api/" + "很长的目录名称/" * 6 + "处理程序.py"
    panel = _panel([_state("api", files=[(" M", long_rel)], modified=1)])

    for cols in (120, 100, 92, 80, 72, 65):
        panel.resize((cols, 12))
        left, main, right = panel.describe_row(1, False)
        width = sum(
            wcswidth(segment.text) for segment in (left + (main or []) + (right or []))
        )
        assert width + (2 if right else 0) <= cols
        assert main[0].text.endswith("处理程序.py")


def test_file_rows_shift_the_icon_by_the_indent():
    panel = _panel([_dirty("api", 1)])

    repo_lanes = "".join(segment.text for segment in panel.describe_row(0, False)[0])
    file_lanes = "".join(segment.text for segment in panel.describe_row(1, False)[0])

    assert file_lanes.index("·") == repo_lanes.index("▼") + wcswidth(PATH_INDENT)


def test_the_timer_does_not_probe_after_the_panel_is_gone():
    snapshots = Mock()
    snapshots.probe.return_value = []
    with patch("pigit.app_workspace.run_async") as run_async:
        panel = WorkspacePanel(
            snapshots=snapshots,
            config=AppConfig(repo_observe=False, icons="off"),
            get_focus_path=lambda: "",
            on_open=Mock(),
        )
        panel.mount()
        panel.unmount()
        panel._probing = False
        before = run_async.call_count
        panel._on_timer()

    assert run_async.call_count == before


def test_the_timer_can_be_installed_again_after_the_loop_disappeared():
    loop_holder: dict = {}
    loop = Mock()
    loop.add_interval.return_value = 3
    options = {
        "snapshots": Mock(),
        "config": AppConfig(repo_observe=False, icons="off"),
        "get_focus_path": lambda: "",
        "on_open": Mock(),
        "refresh_sec": 5,
        "get_loop": lambda: loop_holder.get("loop"),
    }
    with patch("pigit.app_workspace.run_async"):
        panel = WorkspacePanel(**options)
        loop_holder["loop"] = loop
        panel.mount()
        loop_holder["loop"] = None  # the event loop is gone
        panel.unmount()
        assert panel._timer_id is None
        loop_holder["loop"] = loop  # ...and comes back
        panel.mount()

    assert loop.add_interval.call_count == 2


# ---- side preview ----


def test_a_file_row_points_the_preview_at_its_own_repository():
    panel = _panel([_dirty("api", 1), _dirty("web", 2)])
    panel.curr_no = 3  # first file row of web

    assert panel.preview_target() == ("/work/web", "web/file0.py", " M")


def test_a_repo_row_has_no_preview_target():
    panel = _panel([_dirty("api", 1)])

    assert panel.preview_target() is None
    assert panel.preview_title() == ""


def test_the_preview_title_names_the_file_and_its_status():
    panel = _panel([_dirty("api", 1)])
    panel.curr_no = 1

    title = panel.preview_title()

    assert title.startswith("api/api/file0.py")
    assert title.endswith("Modified")


def test_the_panel_satisfies_the_preview_protocol():
    from pigit.termui.types import PreviewPayload

    panel = _panel([_dirty("api", 1)])

    assert isinstance(panel, PreviewPayload)
    assert panel.preview_lines() == []  # loading is the preview panel's job


def test_a_rebuild_re_emits_selection_changed_so_the_preview_follows():
    from pigit.termui.types import EVT_SELECTION_CHANGED

    panel = _panel([_dirty("api", 1)])
    emitted: list[object] = []
    panel.emit = lambda action, **kwargs: emitted.append(action)

    panel._apply_states([_dirty("api", 2)])

    # The side preview is driven by this event, and OptionList only emits it on
    # cursor moves — a refresh can move the cursor by itself.
    assert EVT_SELECTION_CHANGED in emitted


def test_resizing_does_not_emit_a_selection_change():
    """Emitting from a layout pass loads a diff, which renders, which lays out
    again — a window resize would spin the event loop."""
    from pigit.termui.types import EVT_SELECTION_CHANGED

    panel = _panel([_dirty("api", 3)])
    emitted: list[object] = []
    panel.emit = lambda action, **kwargs: emitted.append(action)

    panel.resize((70, 12))
    panel.resize((120, 30))

    assert EVT_SELECTION_CHANGED not in emitted


# ---- copy ----


def _copied(panel: WorkspacePanel) -> str:
    """The text ``copy_path`` hands the clipboard, run through its worker."""
    with patch("pigit.app_workspace.run_async") as run:
        panel.copy_path()
    (work,) = run.call_args[0][:1]
    with patch("pigit.app_workspace.copy_to_clipboard") as copy:
        work()
    return copy.call_args[0][0]


def test_copy_takes_the_repository_path_of_a_repo_row():
    panel = _panel([_dirty("api", 1)])
    panel.curr_no = 0

    assert _copied(panel) == "/work/api"


def test_copy_takes_the_absolute_path_of_a_file_row():
    panel = _panel([_dirty("api", 1)])
    panel.curr_no = 1

    assert _copied(panel) == "/work/api/api/file0.py"


def test_copy_keeps_the_trailing_slash_of_an_untracked_directory():
    panel = _panel([_state("api", files=[("??", "build/")])])
    panel.curr_no = 1

    assert _copied(panel) == "/work/api/build/"


def test_copy_on_an_empty_workspace_does_nothing():
    panel = _panel([])

    with patch("pigit.app_workspace.run_async") as run:
        panel.copy_path()

    run.assert_not_called()


# ---- side diff preview ----


def test_ctrl_p_asks_whether_to_show_the_diff_preview():
    toggle = Mock()
    panel = _panel([_dirty("api", 1)], on_toggle_preview=toggle)

    panel._key_handlers["ctrl p"]()

    assert toggle.call_count == 1


def test_ctrl_p_without_a_handler_is_a_no_op():
    panel = _panel([_dirty("api", 1)])

    panel._key_handlers["ctrl p"]()
