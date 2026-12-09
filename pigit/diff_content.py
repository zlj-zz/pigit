"""
Module: pigit/diff_content.py
Description: Sync unified-diff / plain-file structure for DiffViewer (no Git).
Author: Zev
Date: 2026-08-24
"""

from __future__ import annotations

import dataclasses
import difflib
import logging
import re

from pigit.termui import palette
from pigit.termui.primitives import (
    format_line_number,
    merge_ranges,
    plain,
    tokenize_with_positions,
)
from pigit.termui.syntax import (
    SyntaxTokenizer,
    conflict_kind,
    scan_multiline,
    tracks_multiline,
)
from pigit.termui.wcwidth_table import wcswidth

from .app_theme import THEME

_logger = logging.getLogger(__name__)

_HUNK_HEADER_RE = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")

# A combined merge diff wraps one ``-`` range per parent and a single ``+``
# range for the result in (parents + 1) ``@`` marks:
# ``@@@ -1,4 -1,4 +1,4 @@@``.
_COMBINED_HUNK_HEADER_RE = re.compile(
    r"^@@@+ -(\d+)(?:,\d+)?(?: -\d+(?:,\d+)?)* \+(\d+)(?:,\d+)? @@@+$"
)


def _hunk_header_starts(line: str) -> tuple[int, int] | None:
    """Return ``(old_start, new_start)`` from a unified or combined hunk header.

    A combined diff has several old sides (one per parent); the leftmost
    parent's start is returned for ``old_start`` because the single-number
    gutter cannot show all of them. Returns ``None`` for an unrecognised
    ``@@`` line.
    """
    m = _HUNK_HEADER_RE.search(line)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _COMBINED_HUNK_HEADER_RE.search(line)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


# Plain ``a/path b/path`` or quoted ``"a/my file" "b/my file"`` (git quotes
# paths that contain spaces). Alternate groups keep a single match object.
_DIFF_GIT_RE = re.compile(r'^diff --git (?:"a/(.+)"|a/(.+)) (?:"b/(.+)"|b/(.+))$')

# A combined merge diff names a single path and carries no ``a/``/``b/``
# prefix: ``diff --cc path`` (or ``diff --combined path``).
_COMBINED_DIFF_RE = re.compile(r"^diff --(?:cc|combined) (.+)$")


def path_from_diff_line(line: str) -> str:
    """Return the real (new-side) file path from a file-boundary line.

    ``git`` uses ``dev/null`` for the missing side of a diff: a deletion has
    ``b/dev/null`` and an addition has ``a/dev/null``. Fall back to the other
    side so a deleted file reads as its real path.
    """
    combined = _COMBINED_DIFF_RE.match(line)
    if combined:
        return combined.group(1).strip('"')
    m = _DIFF_GIT_RE.match(line)
    if not m:
        return ""
    raw = (m.group(3) or m.group(4) or "").strip('"')
    if raw == "dev/null":
        raw = (m.group(1) or m.group(2) or "").strip('"')
    return raw


def needs_full_source(lang: str) -> bool:
    """True when *lang* needs full-file side sources for accurate masking.

    Single-source predicate with the scanner (``syntax.tracks_multiline``):
    side sources are only fetched for languages whose multi-line scan is
    enabled, so the fetch list and the scan can never diverge.
    """
    return tracks_multiline(lang)


# A render token is (text, fg_rgb, display_width, word_diff_bg_or_None, style_flags).
RenderToken = tuple[str, tuple[int, int, int], int, tuple[int, int, int] | None, int]
RenderLine = list[RenderToken]
WordDiffSegment = tuple[str, str | None, int]


@dataclasses.dataclass
class Hunk:
    """A single diff hunk boundary."""

    start: int  # index into lines (includes @@ line)
    end: int  # index into lines (excludes next @@ or EOF)
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    file_header_start: int  # index of 'diff --git' line for this file


@dataclasses.dataclass
class DiffContent:
    """Parsed diff or plain-file structure consumed by DiffViewer.

    Syntax tokens for large diffs are produced asynchronously by the viewer
    via :meth:`pre_tokenize_with`; this type only owns sync structure.
    """

    TAB_WIDTH = 8
    # Word-diffing a change group joins both sides and runs SequenceMatcher
    # once (quadratic in tokens: measured ~3ms at 80 tokens/side, ~26ms at
    # 400, ~80ms at 600 — all-rewritten lines being the worst case). Above
    # this many tokens the group counts as a rewrite and keeps only the
    # line-level +/- background, so a large diff cannot stall the UI thread
    # that builds the structure.
    WORD_DIFF_MAX_TOKENS = 800
    LINE_NO_STR_WIDTH = 4
    DENSITY_SHORT = 10
    DENSITY_MEDIUM = 30
    DENSITY_LONG = 60

    lines: list[str]
    hunks: list[Hunk]
    heatmap: list[str]
    heatmap_colors: list[tuple[int, int, int]]
    line_numbers: list[str]
    line_langs: list[str]
    multiline_mask: list[str | None]
    word_diff_segments: list[list[WordDiffSegment]]

    @property
    def hunk_starts(self) -> list[int]:
        """Start indices of each hunk (for navigation)."""
        return [h.start for h in self.hunks]

    @classmethod
    def from_diff_lines(
        cls,
        diff_lines: list[str],
        *,
        word_diff: bool,
        tokenizer: SyntaxTokenizer,
        sources: dict[str, tuple[list[str] | None, list[str] | None]] | None = None,
    ) -> DiffContent:
        """Build structure from a unified diff (tabs expanded, CR stripped).

        Args:
            diff_lines: Unified diff text lines.
            word_diff: Compute intra-line change segments.
            tokenizer: Shared syntax tokenizer.
            sources: Optional full-file side sources keyed by the new-side
                path (``{path: (old_lines | None, new_lines | None)}``). When
                present, the multi-line mask is looked up from the real file
                content instead of being derived from the diff fragment.
        """
        lines: list[str] = []
        for line in diff_lines:
            cleaned = plain(line).replace("\r", "")
            if "\t" in cleaned:
                cleaned = cleaned.expandtabs(cls.TAB_WIDTH)
            lines.append(cleaned)

        hunks = cls._parse_hunks(lines)
        heatmap: list[str] = []
        heatmap_colors: list[tuple[int, int, int]] = []
        for line in lines:
            sym, color = cls._heatmap_entry(line)
            heatmap.append(sym)
            heatmap_colors.append(color)

        line_numbers = cls._compute_line_numbers(lines)
        line_langs = cls._detect_line_languages(lines, tokenizer)
        if sources:
            multiline_mask = cls.multiline_mask_from_sources(
                lines, line_langs, tokenizer, sources
            )
        else:
            multiline_mask = tokenizer.compute_multiline_mask(lines, line_langs)
        word_diff_segments: list[list[WordDiffSegment]] = [[] for _ in lines]
        if word_diff:
            cls._fill_word_diff_segments(lines, hunks, word_diff_segments)

        return cls(
            lines=lines,
            hunks=hunks,
            heatmap=heatmap,
            heatmap_colors=heatmap_colors,
            line_numbers=line_numbers,
            line_langs=line_langs,
            multiline_mask=multiline_mask,
            word_diff_segments=word_diff_segments,
        )

    @classmethod
    def from_plain_lines(
        cls,
        plain_lines: list[str],
        *,
        language: str,
        tokenizer: SyntaxTokenizer,
    ) -> DiffContent:
        """Build structure for File History (no hunks; sequential line numbers)."""
        lines: list[str] = []
        for line in plain_lines:
            cleaned = plain(line).replace("\r", "")
            if "\t" in cleaned:
                cleaned = cleaned.expandtabs(cls.TAB_WIDTH)
            lines.append(cleaned)

        line_numbers = [
            format_line_number(i + 1, cls.LINE_NO_STR_WIDTH) for i in range(len(lines))
        ]
        line_langs = [language] * len(lines)
        return cls(
            lines=lines,
            hunks=[],
            heatmap=[" "] * len(lines),
            heatmap_colors=[THEME.fg_dim] * len(lines),
            line_numbers=line_numbers,
            line_langs=line_langs,
            multiline_mask=tokenizer.compute_multiline_mask(
                lines, line_langs, strip_diff_prefix=False
            ),
            word_diff_segments=[[] for _ in lines],
        )

    def pre_tokenize_plain(self, tokenizer: SyntaxTokenizer) -> list[RenderLine]:
        """Pre-tokenize plain file content (no diff prefixes) — sync path."""
        result: list[RenderLine] = []
        for i, line in enumerate(self.lines):
            lang = self.line_langs[i] if i < len(self.line_langs) else "generic"
            if lang != "plain" and conflict_kind(line) is not None:
                result.append(
                    [
                        (
                            line,
                            tokenizer.resolve_color("conflict", lang),
                            wcswidth(line),
                            None,
                            0,
                        )
                    ]
                )
                continue
            ml_type = self.multiline_mask[i] if i < len(self.multiline_mask) else None
            if lang == "plain":
                tokens = [(line, "plain")]
            elif ml_type is not None:
                tokens = [(line, ml_type)]
            elif lang == "md":
                tokens = tokenizer.tokenize_markdown(line)
            else:
                tokens = tokenizer.tokenize(line, lang)
            result.append(
                [
                    (
                        text,
                        (
                            THEME.fg_primary
                            if ttype == "plain"
                            else tokenizer.resolve_color(ttype, lang)
                        ),
                        wcswidth(text),
                        None,
                        0,
                    )
                    for text, ttype in tokens
                ]
            )
        return result

    @staticmethod
    def is_file_header(line: str) -> bool:
        """True for ``---`` / ``+++`` file headers."""
        return line.startswith("--- ") or line.startswith("+++ ")

    @staticmethod
    def is_file_boundary(line: str) -> bool:
        """True for the line that opens a file's block in a diff.

        Matched by prefix rather than :data:`_DIFF_GIT_RE` because a combined
        merge diff opens a file with ``diff --cc`` (or ``diff --combined``),
        which that pattern -- built for the two-path ``diff --git a/… b/…``
        form -- does not match. Every reader of this predicate decides where
        one file's block ends, so the narrow test let a combined diff's
        headers be read as the previous file's content. Nothing in a hunk can
        be mistaken for a boundary: git prefixes every content line.
        """
        return line.startswith("diff --")

    @staticmethod
    def is_add_line(line: str) -> bool:
        """True for added diff lines (not ``+++`` headers)."""
        return line.startswith("+") and not line.startswith("+++")

    @staticmethod
    def is_del_line(line: str) -> bool:
        """True for deleted diff lines (not ``---`` headers)."""
        return line.startswith("-") and not line.startswith("---")

    @staticmethod
    def word_diff_ranges(
        old: str, new: str
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """Return changed ``(start, end)`` ranges for a single line pair."""
        del_lines, add_lines = DiffContent.word_diff_ranges_for_lines([old], [new])
        return del_lines[0], add_lines[0]

    @staticmethod
    def word_diff_ranges_for_lines(
        old_lines: list[str], new_lines: list[str]
    ) -> tuple[list[list[tuple[int, int]]], list[list[tuple[int, int]]]]:
        """Per-line changed ranges for one change group, diffed as one stream.

        A group's old and new text is joined with newlines and diffed once, as
        ``git diff --word-diff`` does, instead of pairing lines by index: when
        the two sides have different lengths the words still line up with their
        counterparts rather than being compared to an unrelated neighbour.

        Args:
            old_lines: Removed line bodies (diff prefix already stripped).
            new_lines: Added line bodies (diff prefix already stripped).

        Returns:
            ``(per_old_line_ranges, per_new_line_ranges)`` — each a list with
            one range list per input line, in that line's own coordinates.
            Ranges are freed of leading/trailing whitespace, so indentation is
            never highlighted (a range that bridges two lines would otherwise
            start at column 0 of the following line).
        """
        if not old_lines or not new_lines:
            return [[] for _ in old_lines], [[] for _ in new_lines]
        del_ranges, add_ranges = DiffContent._stream_word_ranges(
            "\n".join(old_lines), "\n".join(new_lines)
        )
        return (
            DiffContent.trim_range_padding(
                old_lines, DiffContent.split_ranges_by_line(old_lines, del_ranges)
            ),
            DiffContent.trim_range_padding(
                new_lines, DiffContent.split_ranges_by_line(new_lines, add_ranges)
            ),
        )

    @staticmethod
    def trim_range_padding(
        lines: list[str],
        per_line_ranges: list[list[tuple[int, int]]],
    ) -> list[list[tuple[int, int]]]:
        """Drop whitespace at both ends of every range, discarding empties.

        Indentation is never part of a change: a range that only pads into a
        line's leading whitespace would paint a run of blank cells.
        """
        trimmed: list[list[tuple[int, int]]] = []
        for line, ranges in zip(lines, per_line_ranges):
            kept: list[tuple[int, int]] = []
            for start, end in ranges:
                while start < end and line[start].isspace():
                    start += 1
                while end > start and line[end - 1].isspace():
                    end -= 1
                if end > start:
                    kept.append((start, end))
            trimmed.append(kept)
        return trimmed

    @staticmethod
    def _stream_word_ranges(
        old_text: str, new_text: str
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """Changed ranges over two (possibly multi-line) texts.

        Tokens are whitespace-delimited words (see
        :func:`~pigit.termui.primitives.word_diff.tokenize_with_positions`),
        so no range can consist of whitespace alone: an indentation-only edit
        is not a word change and paints nothing.
        """
        old_tokens, old_positions = tokenize_with_positions(old_text)
        new_tokens, new_positions = tokenize_with_positions(new_text)
        if len(old_tokens) + len(new_tokens) > DiffContent.WORD_DIFF_MAX_TOKENS:
            # Wholesale rewrites cost seconds in SequenceMatcher (quadratic) and
            # would gain nothing: the line-level +/- background already marks
            # them. Skipped so a large diff cannot freeze the UI thread.
            return [], []

        matcher = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)
        matches = matcher.get_matching_blocks()

        del_ranges: list[tuple[int, int]] = []
        add_ranges: list[tuple[int, int]] = []
        old_tok = 0
        new_tok = 0
        for m in matches:
            if old_tok < m.a:
                start = old_positions[old_tok][0]
                end = old_positions[m.a - 1][1]
                del_ranges.append((start, end))
            if new_tok < m.b:
                start = new_positions[new_tok][0]
                end = new_positions[m.b - 1][1]
                add_ranges.append((start, end))
            old_tok = m.a + m.size
            new_tok = m.b + m.size

        return merge_ranges(del_ranges), merge_ranges(add_ranges)

    @staticmethod
    def split_ranges_by_line(
        lines: list[str], ranges: list[tuple[int, int]]
    ) -> list[list[tuple[int, int]]]:
        """Map ``"\\n"``-joined-text ranges back to per-line local ranges.

        A range spanning a newline yields one clamped range per line it covers;
        a range covering only the newline itself contributes nothing.
        """
        per_line: list[list[tuple[int, int]]] = [[] for _ in lines]
        offset = 0
        for idx, line in enumerate(lines):
            line_end = offset + len(line)
            for start, end in ranges:
                if end <= offset:
                    continue
                if start >= line_end:
                    break  # ranges are sorted; nothing left for this line
                local_start = max(start, offset) - offset
                local_end = min(end, line_end) - offset
                if local_end > local_start:
                    per_line[idx].append((local_start, local_end))
            offset = line_end + 1  # + the joining newline
        return per_line

    @staticmethod
    def ranges_to_segments(
        text: str, ranges: list[tuple[int, int]], kind: str
    ) -> list[WordDiffSegment]:
        """Split ``text`` into unchanged / changed segments from sorted ranges."""
        segments: list[WordDiffSegment] = []
        last = 0
        for start, end in ranges:
            if start > last:
                segments.append((text[last:start], None, wcswidth(text[last:start])))
            segments.append((text[start:end], kind, wcswidth(text[start:end])))
            last = end
        if last < len(text):
            segments.append((text[last:], None, wcswidth(text[last:])))
        return segments

    @staticmethod
    def pre_tokenize_with(
        content: list[str],
        line_langs: list[str],
        multiline_mask: list[str | None],
        tokenizer: SyntaxTokenizer,
        word_diff_segments: list[list[WordDiffSegment]] | None = None,
    ) -> list[RenderLine]:
        """Pre-tokenize all lines with a state snapshot (thread-safe, no viewer self)."""
        result: list[RenderLine] = []
        for i, line in enumerate(content):
            lang = line_langs[i] if i < len(line_langs) else "generic"
            if line.startswith("@@"):
                tokens = tokenizer.tokenize_diff_hunk(line)
                result.append(
                    [
                        (
                            text,
                            (
                                THEME.fg_primary
                                if ttype == "plain"
                                else tokenizer.resolve_color(ttype, lang)
                            ),
                            wcswidth(text),
                            None,
                            0,
                        )
                        for text, ttype in tokens
                    ]
                )
                continue
            if line.startswith("\\"):
                result.append([])
                continue

            if line.startswith("--- ") or line.startswith("+++ "):
                code = line
            elif line and line[0] in "+- ":
                code = line[1:]
            else:
                code = line

            # Conflict markers are first-class tokens: never lexed, even when
            # they fall inside a real multi-line comment region.
            if lang != "plain" and conflict_kind(code) is not None:
                result.append(
                    [
                        (
                            code,
                            tokenizer.resolve_color("conflict", lang),
                            wcswidth(code),
                            None,
                            0,
                        )
                    ]
                )
                continue
            ml_type = multiline_mask[i] if i < len(multiline_mask) else None

            segments = (
                word_diff_segments[i]
                if word_diff_segments
                and i < len(word_diff_segments)
                and word_diff_segments[i]
                else None
            )
            if segments is not None:
                line_result: RenderLine = []
                for seg_text, seg_kind, _ in segments:
                    if lang == "plain":
                        seg_tokens = [(seg_text, "plain")]
                    elif ml_type is not None:
                        seg_tokens = [(seg_text, ml_type)]
                    elif lang == "md":
                        seg_tokens = tokenizer.tokenize_markdown(seg_text)
                    else:
                        seg_tokens = tokenizer.tokenize(seg_text, lang)
                    seg_bg = None
                    if seg_kind == "add":
                        seg_bg = THEME.bg_word_diff_add
                    elif seg_kind == "del":
                        seg_bg = THEME.bg_word_diff_del
                    for text, ttype in seg_tokens:
                        fg = (
                            THEME.fg_primary
                            if ttype == "plain"
                            else tokenizer.resolve_color(ttype, lang)
                        )
                        line_result.append(
                            (
                                text,
                                fg,
                                wcswidth(text),
                                seg_bg,
                                palette.STYLE_ITALIC if seg_bg is not None else 0,
                            )
                        )
                result.append(line_result)
                continue

            if lang == "plain":
                tokens = [(code, "plain")]
            elif ml_type is not None:
                tokens = [(code, ml_type)]
            elif lang == "md":
                tokens = tokenizer.tokenize_markdown(code)
            else:
                tokens = tokenizer.tokenize(code, lang)
            result.append(
                [
                    (
                        text,
                        (
                            THEME.fg_primary
                            if ttype == "plain"
                            else tokenizer.resolve_color(ttype, lang)
                        ),
                        wcswidth(text),
                        None,
                        0,
                    )
                    for text, ttype in tokens
                ]
            )
        return result

    @classmethod
    def _parse_hunks(cls, content: list[str]) -> list[Hunk]:
        """Parse hunk boundaries from diff content in a single pass."""
        hunks: list[Hunk] = []
        current_start: int | None = None
        file_header_start = 0
        old_start = new_start = old_count = new_count = 0

        for i, line in enumerate(content):
            if cls.is_file_boundary(line):
                if current_start is not None:
                    hunks.append(
                        Hunk(
                            start=current_start,
                            end=i,
                            old_start=old_start,
                            old_count=old_count,
                            new_start=new_start,
                            new_count=new_count,
                            file_header_start=file_header_start,
                        )
                    )
                    current_start = None
                file_header_start = i
                continue

            if line.startswith("@@"):
                if current_start is not None:
                    hunks.append(
                        Hunk(
                            start=current_start,
                            end=i,
                            old_start=old_start,
                            old_count=old_count,
                            new_start=new_start,
                            new_count=new_count,
                            file_header_start=file_header_start,
                        )
                    )
                current_start = i
                m = _HUNK_HEADER_RE.match(line)
                if m:
                    old_start = int(m.group(1))
                    new_start = int(m.group(2))
                    old_count = cls._parse_count(line, is_old=True)
                    new_count = cls._parse_count(line, is_old=False)
                else:
                    old_start = new_start = 0
                    old_count = new_count = 1

        if current_start is not None:
            hunks.append(
                Hunk(
                    start=current_start,
                    end=len(content),
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    file_header_start=file_header_start,
                )
            )
        return hunks

    @staticmethod
    def _parse_count(header_line: str, *, is_old: bool) -> int:
        """Parse hunk count from @@ header. Omitted count defaults to 1."""
        if is_old:
            pattern = r"-(\d+)(?:,(\d+))?"
        else:
            pattern = r"\+(\d+)(?:,(\d+))?"
        m = re.search(pattern, header_line)
        if not m:
            return 1
        count_str = m.group(2)
        return int(count_str) if count_str is not None else 1

    @classmethod
    def _detect_line_languages(
        cls, content: list[str], tokenizer: SyntaxTokenizer
    ) -> list[str]:
        """Scan file headers to determine per-line language."""
        result: list[str] = []
        current_lang = "generic"
        saw_diff = False
        for line in content:
            if cls.is_file_boundary(line):
                saw_diff = True
                path = path_from_diff_line(line)
                if path:
                    current_lang = tokenizer.detect_language(path)
                result.append("plain")
            elif not saw_diff:
                result.append("plain")
            elif line.startswith("--- ") or line.startswith("+++ "):
                if line.startswith("+++ "):
                    filename = line[4:]
                    if filename.startswith("b/"):
                        filename = filename[2:]
                    current_lang = tokenizer.detect_language(filename)
                result.append("plain")
            else:
                result.append(current_lang)
        return result

    @classmethod
    def _heatmap_entry(cls, line: str) -> tuple[str, tuple[int, int, int]]:
        """Return (density_symbol, color) for a single diff line."""
        if cls.is_file_header(line):
            return " ", THEME.fg_dim
        if cls.is_add_line(line):
            density = cls._line_density(line)
            return (
                ["░", "▒", "▓", "█"][min(density, 3)],
                THEME.fg_success,
            )
        if cls.is_del_line(line):
            density = cls._line_density(line)
            return (
                ["░", "▒", "▓", "█"][min(density, 3)],
                THEME.fg_danger,
            )
        return " ", THEME.fg_dim

    @classmethod
    def _line_density(cls, line: str) -> int:
        """Heuristic density based on line length."""
        length = len(line.strip())
        if length < cls.DENSITY_SHORT:
            return 0
        if length < cls.DENSITY_MEDIUM:
            return 1
        if length < cls.DENSITY_LONG:
            return 2
        return 3

    @classmethod
    def diff_line_sides(cls, content: list[str]) -> list[tuple[int | None, int | None]]:
        """Per-line ``(old_no, new_no)`` (1-based) from unified-diff counters.

        ``-`` lines carry only the old number, ``+`` lines only the new,
        context lines both. Headers, ``@@`` markers, and ``\\ No newline``
        lines are ``(None, None)``. A malformed ``@@`` header resets both
        counters to zero (mirrors :meth:`_compute_line_numbers`).
        """
        sides: list[tuple[int | None, int | None]] = []
        old_line = 0
        new_line = 0
        in_hunk = False
        for line in content:
            if cls.is_file_boundary(line):
                in_hunk = False
                sides.append((None, None))
            elif line.startswith("@@"):
                starts = _hunk_header_starts(line)
                if starts is not None:
                    old_line, new_line = starts
                else:
                    _logger.warning("Unexpected @@ line format: %r", line)
                    old_line = 0
                    new_line = 0
                in_hunk = True
                sides.append((None, None))
            elif not in_hunk:
                # File-header block: index / modes / --- / +++ / rename info.
                sides.append((None, None))
            elif line.startswith("\\"):
                sides.append((None, None))
            elif cls.is_add_line(line):
                sides.append((None, new_line))
                new_line += 1
            elif cls.is_del_line(line):
                sides.append((old_line, None))
                old_line += 1
            else:
                sides.append((old_line, new_line))
                old_line += 1
                new_line += 1
        return sides

    @classmethod
    def multiline_mask_from_sources(
        cls,
        content: list[str],
        line_langs: list[str],
        tokenizer: SyntaxTokenizer,
        sources: dict[str, tuple[list[str] | None, list[str] | None]],
    ) -> list[str | None]:
        """Per-line multi-line mask resolved from full-file side sources.

        Each side is scanned once as a contiguous whole file; diff lines then
        look up their own side — ``-`` reads the old mask, ``+``/context the
        new mask (context shows the current new-side state). Lines whose file
        has no sources or whose language does not track multi-line state are
        ``None``.
        """
        sides = cls.diff_line_sides(content)
        mask: list[str | None] = [None] * len(content)
        old_masks: dict[str, list[str | None]] = {}
        new_masks: dict[str, list[str | None]] = {}
        current_path: str | None = None

        for i, line in enumerate(content):
            if cls.is_file_boundary(line):
                current_path = path_from_diff_line(line)
                continue
            if line.startswith("@@") or line.startswith("\\"):
                continue
            if cls.is_file_header(line):
                continue

            lang = line_langs[i] if i < len(line_langs) else "generic"
            if not needs_full_source(lang):
                continue
            source = sources.get(current_path or "")
            if source is None:
                continue
            old_lines, new_lines = source
            old_no, new_no = sides[i]

            if cls.is_del_line(line):
                side_lines, side_no, cache = old_lines, old_no, old_masks
            else:
                side_lines, side_no, cache = new_lines, new_no, new_masks
            if (
                side_lines is None
                or side_no is None
                or not 1 <= side_no <= len(side_lines)
            ):
                continue

            scanned = cache.get(current_path or "")
            if scanned is None:
                scanned = scan_multiline(
                    side_lines,
                    lang,
                    strip_prefix=False,
                    reset_lines=lambda _line: False,
                )
                cache[current_path or ""] = scanned
            mask[i] = scanned[side_no - 1]
        return mask

    @classmethod
    def _compute_line_numbers(cls, content: list[str]) -> list[str]:
        """Compute line numbers for each diff line by parsing @@ headers.

        A line is numbered only when it is a line of a file, which means it
        lies inside a hunk. Everything else in the stream -- the ``git show``
        preamble, a file's ``diff --git`` / ``index`` / ``new file mode``
        headers, the hunk header itself -- is metadata and takes no number.
        Classifying by first character instead numbered all of that as context
        lines, so the column ran 0,1,2,... through the commit subject and then
        restarted at the hunk's own first line.
        """
        line_numbers: list[str] = []
        old_line = 0
        new_line = 0
        in_hunk = False
        for line in content:
            if line.startswith("@@"):
                starts = _hunk_header_starts(line)
                if starts is not None:
                    old_line, new_line = starts
                else:
                    _logger.warning("Unexpected @@ line format: %r", line)
                    old_line = 0
                    new_line = 0
                in_hunk = True
                line_numbers.append("")
            elif cls.is_file_boundary(line):
                in_hunk = False
                line_numbers.append("")
            elif not in_hunk:
                line_numbers.append("")
            elif cls.is_file_header(line):
                line_numbers.append("")
            elif cls.is_add_line(line):
                line_numbers.append(format_line_number(new_line, cls.LINE_NO_STR_WIDTH))
                new_line += 1
            elif cls.is_del_line(line):
                line_numbers.append(format_line_number(old_line, cls.LINE_NO_STR_WIDTH))
                old_line += 1
            elif line.startswith("\\"):
                line_numbers.append("")
            else:
                line_numbers.append(format_line_number(new_line, cls.LINE_NO_STR_WIDTH))
                old_line += 1
                new_line += 1
        return line_numbers

    @classmethod
    def _fill_word_diff_segments(
        cls,
        content: list[str],
        hunks: list[Hunk],
        segments: list[list[WordDiffSegment]],
    ) -> None:
        """Word-diff each ``-``/``+`` change group and fill word segments.

        Groups are per change run (a ``-`` run and the ``+`` run that follows),
        not the whole hunk: pairing across unrelated groups compares a deletion
        with an insertion from another place in the file.
        """
        for hunk in hunks:
            for minus_idxs, plus_idxs in cls._change_groups(content, hunk):
                old_lines = [content[idx][1:] for idx in minus_idxs]
                new_lines = [content[idx][1:] for idx in plus_idxs]
                del_lines, add_lines = cls.word_diff_ranges_for_lines(
                    old_lines, new_lines
                )
                for idx, ranges in zip(minus_idxs, del_lines):
                    segments[idx] = cls.ranges_to_segments(
                        content[idx][1:], ranges, "del"
                    )
                for idx, ranges in zip(plus_idxs, add_lines):
                    segments[idx] = cls.ranges_to_segments(
                        content[idx][1:], ranges, "add"
                    )

    @staticmethod
    def _change_groups(
        content: list[str], hunk: Hunk
    ) -> list[tuple[list[int], list[int]]]:
        """Split a hunk into ``(removed idxs, added idxs)`` change runs.

        ``git`` emits each change run as its removals followed by its
        additions, with context lines between runs. Only runs with both sides
        produce segments: word-diff needs a counterpart to compare against, and
        a pure insertion or deletion is already marked by the line background.
        """
        groups: list[tuple[list[int], list[int]]] = []
        idx = hunk.start + 1
        while idx < hunk.end:
            if not DiffContent.is_del_line(content[idx]):
                idx += 1
                continue
            minus_idxs: list[int] = []
            while idx < hunk.end and DiffContent.is_del_line(content[idx]):
                minus_idxs.append(idx)
                idx += 1
            plus_idxs: list[int] = []
            while idx < hunk.end and DiffContent.is_add_line(content[idx]):
                plus_idxs.append(idx)
                idx += 1
            if plus_idxs:
                groups.append((minus_idxs, plus_idxs))
        return groups
