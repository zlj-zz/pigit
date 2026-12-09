# -*- coding: utf-8 -*-
"""
Module: tests/ext/test_lcstat_pool.py
Description: Process-pool dispatch decision for `--count` directory counting.
Author: Zev
Date: 2026-12-09
"""

from __future__ import annotations

from pigit.ext.lcstat import PARALLEL_THRESHOLD, _should_parallelize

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
