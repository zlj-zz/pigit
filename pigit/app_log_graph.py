"""
Module: pigit/app_log_graph.py
Description: Pure algorithm for inline merge-graph layout per commit row.
Author: Zev
Date: 2026-05-04
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from collections.abc import Sequence

from .app_types import GraphRow

if TYPE_CHECKING:
    from pigit.git.model import Commit


class GraphLayout:
    """Incremental merge-graph layout for commits in ``git log`` order.

    The lane state is carried across calls, so history that arrives in batches
    (the commit panel streams it) extends the same layout instead of
    recomputing it from the first commit.
    """

    def __init__(self) -> None:
        self._lanes: list[str | None] = []

    def extend(self, commits: Sequence[Commit]) -> list[GraphRow]:
        """Append rows for the next *commits* (newest-first, as ``git log`` emits).

        For each commit:

        1. Find lanes whose expected SHA matches the commit (``incoming``).
           The smallest is the commit's own lane; the rest close on this row.
        2. Replace the commit lane with the commit's first parent (or clear it).
        3. For each additional parent (merge), open a new lane to the right of
           ``commit_lane``.
        4. Clear the lanes that closed, then trim trailing ``None`` slots so
           column count tracks the active set.

        The closing lanes are cleared only after the parents are allocated:
        they still hold this commit's SHA while allocation runs, so the
        allocator cannot hand them out again on the same row.
        """
        lanes = self._lanes
        rows: list[GraphRow] = []

        for commit in commits:
            sha = commit.sha
            parents = list(commit.parents)

            lanes_before = list(lanes)

            incoming = [i for i, s in enumerate(lanes) if s == sha]
            if incoming:
                commit_lane = min(incoming)
                closed_lanes = sorted(set(incoming) - {commit_lane})
            else:
                commit_lane = _alloc_lane(lanes, prefer_after=0)
                closed_lanes = []

            lanes[commit_lane] = parents[0] if parents else None

            for parent_sha in parents[1:]:
                slot = _alloc_lane(lanes, prefer_after=commit_lane + 1)
                lanes[slot] = parent_sha

            for i in closed_lanes:
                lanes[i] = None

            while lanes and lanes[-1] is None:
                lanes.pop()

            rows.append(
                GraphRow(
                    lanes_before=lanes_before,
                    commit_lane=commit_lane,
                    lanes_after=list(lanes),
                )
            )

        return rows


def compute_graph_rows(commits: Sequence[Commit]) -> list[GraphRow]:
    """Graph rows for a whole commit list (see :class:`GraphLayout`)."""
    return GraphLayout().extend(commits)


def _alloc_lane(lanes: list[str | None], *, prefer_after: int = 0) -> int:
    """First ``None`` slot at index ``>= prefer_after``; append otherwise."""
    for i in range(prefer_after, len(lanes)):
        if lanes[i] is None:
            return i
    lanes.append(None)
    return len(lanes) - 1
