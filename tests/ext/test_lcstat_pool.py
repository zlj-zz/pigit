# -*- coding: utf-8 -*-
"""
Module: tests/ext/test_lcstat_pool.py
Description: Process-pool dispatch decision for `--count` directory counting.
Author: Zev
Date: 2026-12-09
"""

from __future__ import annotations

from pigit.ext.lcstat import (
    FILES_NUM,
    LINES_NUM,
    PARALLEL_THRESHOLD,
    Counter,
    _should_parallelize,
)

MAX_QUEUE = 100


def test_small_directory_runs_inline():
    assert _should_parallelize(1, 0, MAX_QUEUE) is False
    assert _should_parallelize(PARALLEL_THRESHOLD - 1, 0, MAX_QUEUE) is False


def test_threshold_directory_goes_to_pool():
    assert _should_parallelize(PARALLEL_THRESHOLD, 0, MAX_QUEUE) is True
    assert _should_parallelize(PARALLEL_THRESHOLD + 1, 0, MAX_QUEUE) is True


def test_full_queue_runs_inline_even_for_large_directory():
    assert _should_parallelize(PARALLEL_THRESHOLD, MAX_QUEUE - 1, MAX_QUEUE) is True
    assert _should_parallelize(PARALLEL_THRESHOLD, MAX_QUEUE, MAX_QUEUE) is False


def test_inline_directories_are_accumulated(tmp_path):
    """Small directories run inline, and their results must not be dropped."""
    tree = tmp_path / "tree"
    first = tree / "first"
    second = tree / "second"
    first.mkdir(parents=True)
    second.mkdir()

    # Both directories stay far below PARALLEL_THRESHOLD, so neither task
    # enters the process pool; the inline branch must still merge its result.
    (first / "a.py").write_text("line1\nline2\nline3\n")
    (first / "b.py").write_text("only\n")
    (second / "c.py").write_text("x\ny\n")
    expected_size = sum(path.stat().st_size for path in tree.rglob("*.py"))

    counter = Counter(saved_dir=str(tmp_path / "cache"))
    total_size, result, invalids = counter.count_with_multiprocessing(str(tree), False)

    assert invalids == []
    assert result
    assert sum(info[FILES_NUM] for info in result.values()) == 3
    assert sum(info[LINES_NUM] for info in result.values()) == 6
    assert total_size == expected_size
