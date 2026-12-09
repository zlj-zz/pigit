"""
Module: tests/core/test_workspace_config.py
Description: Tests for workspace config discovery, parsing, and validation.
Author: Zev
Date: 2026-12-08
"""

from __future__ import annotations

import os

import pytest

from pigit.workspace_config import (
    DEFAULT_REFRESH_SEC,
    MAX_REFRESH_SEC,
    NO_REFRESH,
    WORKSPACE_FILE_NAME,
    workspace_file_in,
    load_workspace,
    resolve_workspace,
)


@pytest.fixture()
def workspace(tmp_path):
    """A workspace root holding ``api`` and ``web`` directories.

    Returns:
        tuple: (root path, path of the config file, member paths).
    """
    root = tmp_path / "product"
    api = root / "api"
    web = root / "web" / "deploy"
    api.mkdir(parents=True)
    web.mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api", "web/deploy"]\n')
    members = [os.path.realpath(api), os.path.realpath(web)]
    return str(root), str(config), members


# ---- discovery ----


def test_the_workspace_root_has_the_file(workspace):
    root, config, _ = workspace

    assert workspace_file_in(root) == config


def test_a_subdirectory_of_the_workspace_is_not_a_workspace(workspace):
    """A repository inside a workspace opens as a repository: that is what a
    member checkout is for, and the overview is one `cd ..` away."""
    root, _config, _members = workspace
    deep = os.path.join(root, "api", "src", "deep")

    assert workspace_file_in(deep) is None


def test_a_path_that_is_not_a_directory_has_no_workspace(tmp_path):
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api"]\n')

    assert workspace_file_in(str(config)) is None


def test_a_config_one_level_up_is_ignored(workspace):
    root, _config, _members = workspace
    inner = os.path.join(root, "api")

    assert workspace_file_in(inner) is None


def test_no_file_means_none(tmp_path):
    lonely = tmp_path / "lonely"
    lonely.mkdir()

    assert workspace_file_in(str(lonely)) is None


# ---- parsing ----


def test_load_parses_members(workspace):
    _root, config, members = workspace

    resolution = load_workspace(config)

    assert resolution.warnings == []
    assert resolution.config is not None
    assert resolution.config.repo_paths() == members
    assert [repo.name for repo in resolution.config.repos] == ["api", "deploy"]


def test_load_default_is_none_and_first_member_wins(workspace):
    _root, config, members = workspace

    loaded = load_workspace(config).config

    assert loaded is not None
    assert loaded.default == ""
    assert loaded.default_name() == "api"
    assert loaded.default_path() == members[0]


def test_load_accepts_absolute_entries(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "elsewhere" / "repo"
    root.mkdir()
    outside.mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text(f'[workspace]\nrepos = ["{outside}"]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert resolution.config.repo_paths() == [os.path.realpath(outside)]


def test_load_dedupes_paths(tmp_path):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api", "./api"]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert len(resolution.config.repos) == 1
    assert any("repeats an earlier entry" in text for text in resolution.warnings)


def test_load_disambiguates_name_collisions(tmp_path):
    root = tmp_path / "root"
    (root / "one" / "api").mkdir(parents=True)
    (root / "two" / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["one/api", "two/api"]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert [repo.name for repo in resolution.config.repos] == ["api", "api-2"]
    assert any("shares the name" in text for text in resolution.warnings)


def test_load_skips_blank_and_non_string_entries(tmp_path):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api", "", "  ", 7]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert len(resolution.config.repos) == 1
    skipped = [text for text in resolution.warnings if "empty entry skipped" in text]
    assert len(skipped) == 2
    assert any("is not a path string" in text for text in resolution.warnings)


def test_load_rejects_nested_array_with_the_flat_form(tmp_path):
    """``repos = [["a", "b"]]`` is the mistake the message must name."""
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = [["api", "web"]]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any(
        "nested list" in text and 'repos = ["a", "b"]' in text
        for text in resolution.warnings
    )


def test_load_skips_entry_pointing_at_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["."]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any("workspace root itself" in text for text in resolution.warnings)


def test_load_rejects_missing_workspace_section(tmp_path):
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text('[app]\nrepo_observe = false\n')

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any("no [workspace] section" in text for text in resolution.warnings)


def test_load_rejects_empty_repos(tmp_path):
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text("[workspace]\nrepos = []\n")

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any("missing or empty" in text for text in resolution.warnings)


def test_load_rejects_repos_of_wrong_type(tmp_path):
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = "api"\n')

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any("missing or empty" in text for text in resolution.warnings)


def test_load_reports_invalid_toml(tmp_path):
    config = tmp_path / WORKSPACE_FILE_NAME
    config.write_text("[workspace\nrepos = [\n")

    resolution = load_workspace(str(config))

    assert resolution.config is None
    assert any("invalid TOML" in text for text in resolution.warnings)


def test_load_keeps_missing_member_paths(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api"]\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert resolution.config.repo_paths() == [os.path.realpath(root / "api")]


# ---- default ----


def test_default_by_name(tmp_path):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    (root / "web").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api", "web"]\ndefault = "web"\n')

    loaded = load_workspace(str(config)).config

    assert loaded is not None
    assert loaded.default_name() == "web"


def test_default_by_declared_path(tmp_path):
    root = tmp_path / "root"
    (root / "svc" / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["svc/api"]\ndefault = "svc/api"\n')

    loaded = load_workspace(str(config)).config

    assert loaded is not None
    assert loaded.default_name() == "api"


def test_default_unmatched_warns_and_falls_back(tmp_path):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api"]\ndefault = "nope"\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert resolution.config.default_name() == "api"
    assert any("matches no repo" in text for text in resolution.warnings)


def test_default_of_wrong_type_warns(tmp_path):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api"]\ndefault = 3\n')

    resolution = load_workspace(str(config))

    assert resolution.config is not None
    assert any("expected a repo path or name" in text for text in resolution.warnings)


# ---- refresh interval ----


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", DEFAULT_REFRESH_SEC),
        ("refresh_sec = 0", NO_REFRESH),
        ("refresh_sec = 12", 12),
        ("refresh_sec = -5", DEFAULT_REFRESH_SEC),
        ('refresh_sec = "abc"', DEFAULT_REFRESH_SEC),
        ("refresh_sec = 999999", MAX_REFRESH_SEC),
    ],
)
def test_refresh_sec_coercion(tmp_path, raw, expected):
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text(f'[workspace]\nrepos = ["api"]\n{raw}\n')

    loaded = load_workspace(str(config)).config

    assert loaded is not None
    assert loaded.refresh_sec == expected


# ---- resolution ----


def test_resolve_ignores_the_workspace_from_a_member_repository(workspace):
    root, _config, _members = workspace

    resolution = resolve_workspace(None, os.path.join(root, "api"))

    assert resolution.config is None
    assert resolution.warnings == []


def test_resolve_returns_empty_without_file(tmp_path):
    resolution = resolve_workspace(None, str(tmp_path))

    assert resolution.config is None
    assert resolution.warnings == []


def test_resolve_explicit_directory(workspace):
    root, _config, members = workspace

    resolution = resolve_workspace(root)

    assert resolution.config is not None
    assert resolution.config.repo_paths() == members


def test_resolve_explicit_file(workspace):
    _root, config, members = workspace

    resolution = resolve_workspace(config)

    assert resolution.config is not None
    assert resolution.config.repo_paths() == members


def test_resolve_explicit_missing_does_not_fall_back(workspace):
    root, _config, _members = workspace

    resolution = resolve_workspace(os.path.join(root, "api"))

    assert resolution.config is None
    assert any(
        f"no {WORKSPACE_FILE_NAME} there" in text for text in resolution.warnings
    )


def test_member_name_comes_from_the_declared_path(tmp_path):
    """A symlinked member keeps the name the user wrote, not the target's."""
    target = tmp_path / "target" / "api"
    target.mkdir(parents=True)
    root = tmp_path / "root"
    root.mkdir()
    (root / "client-a").symlink_to(target)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["client-a"]\n')

    loaded = load_workspace(str(config)).config

    assert loaded is not None
    assert loaded.repos[0].name == "client-a"
    assert loaded.repos[0].path == os.path.realpath(target)


def test_suffixed_name_does_not_collide_with_a_real_member(tmp_path):
    root = tmp_path / "root"
    for name in ("api", "api-2", "nested/api"):
        (root / name).mkdir(parents=True)
    config = root / WORKSPACE_FILE_NAME
    config.write_text('[workspace]\nrepos = ["api", "api-2", "nested/api"]\n')

    loaded = load_workspace(str(config)).config

    assert loaded is not None
    assert [repo.name for repo in loaded.repos] == ["api", "api-2", "api-3"]


def test_no_workspace_env_skips_discovery(workspace, monkeypatch):
    root, _config, _members = workspace
    monkeypatch.setenv("PIGIT_NO_WORKSPACE", "1")

    resolution = resolve_workspace(None, root)

    assert resolution.config is None
    assert resolution.warnings == []
