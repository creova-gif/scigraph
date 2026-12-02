"""Shared atomic file I/O utilities for SciGraph."""

from __future__ import annotations

import os
import sys
import tempfile
import unicodedata
import warnings
from pathlib import Path

_STRIPPED_CATEGORIES = frozenset({"Cf", "Mn", "Me"})
_MARK_CATEGORIES = frozenset({"Cf", "Mn", "Mc", "Me"})
# FS/GS/RS/US are isspace() control chars that render nothing — they are
# invisible, not whitespace, for boundary purposes.
_INVISIBLE_WS = frozenset("\x1c\x1d\x1e\x1f")


def is_stripped_char(ch: str) -> bool:
    """Chars that contribute no glyph a reader sees: format controls
    (Cf — ZWSP, word joiner, BOM), non-spacing/enclosing marks
    (Mn/Me), non-printing control/unassigned/PUA chars (``\\x01``, Cn,
    Co, Cs — ``x\\x01n`` renders ``xn``), and the FS/GS/RS/US
    separators that report ``isspace()`` but render no gap. Spacing
    marks (Mc) are excluded: they carry their own visible glyph."""
    cat = unicodedata.category(ch)
    if cat in _STRIPPED_CATEGORIES or ch in _INVISIBLE_WS:
        return True
    return cat[0] == "C" and not ch.isspace()


def is_format_or_mark(ch: str) -> bool:
    """Any format control or combining mark (Cf/Mn/Mc/Me). All marks
    render on the neighboring cluster — boundary glue checks must not
    count them as boundaries even though Mc spacing marks keep their own
    glyph and are not stripped from compared text."""
    return unicodedata.category(ch) in _MARK_CATEGORIES


def is_boundary_invisible(ch: str) -> bool:
    """Chars that cannot count as a token boundary: anything stripped
    (invisible) plus Mc marks, which keep a glyph but render on the
    neighboring cluster. Real whitespace and blank-renderers like
    U+2800 stay boundaries."""
    return is_stripped_char(ch) or unicodedata.category(ch) == "Mc"


# Unicode dash/dot/sign/tie/ellipsis variants that glue a word char to a
# following token exactly like their ASCII twins (``x−n`` / ``x․n`` /
# ``x‿n`` / ``x…n`` render as glued compounds). NFKC folds the
# compatibility forms; the literal set covers the rest.
_GLUE_EXTRA = frozenset(
    "‐‑‒–—―−․‥…⋮⋯⋰⋱︙⁖⁘⁙⁚⁛⁜⁝⁞⸪⸫⸬⸭⸰⸆⸇⸈⸖"
    "֊᐀᠆‗⸗⸺⸻⹀゠﹘➖⁃⹝⹃⸚"
    "··‧∙⋅・᛫⸱⸳⸼⸽⸓⹊"
    "~∼⁓〜〰"
    "∕⁄"
)

# ASCII-punct lookalikes that NFKC leaves unchanged — spacing-clone
# accents render as their base glyph (``˙`` reads ``.``, ``ˍ`` reads
# ``_``, ``ˉ``/``¯``/``‾``/``˗`` read ``-``). The fold target's class
# decides glue vs prose: ``._+-``/``_GLUE_EXTRA`` targets (including
# ``~``/``˜``/``˘``) bind the token; quote/comma/degree targets are
# ordinary punctuation — those entries are documentation (the char
# would classify identically without them) except for ``ˊ``/``ˋ``,
# where the fold is load-bearing: both are ``\\w`` letters (Lm) that
# would otherwise glue while rendering as a quote.
_LOOKALIKE_FOLD = {
    "\u02d9": ".", "\u02f3": ".", "\u02cd": "_", "\u02c9": "-",
    "\u00af": "-", "\u02d7": "-", "\u203e": "-", "\u00b4": "'",
    "\u02ca": "'", "\u02cb": "`", "\u00a8": '"', "\u02dd": '"',
    "\u00b8": ",", "\u02db": ",", "\u02dc": "~", "\u02d8": "~",
    "\u02da": "\u00b0",
}


def is_word_glue(ch: str) -> bool:
    """``\\w.+-`` plus connector punctuation (Pc — ``_`` and the tie
    joiners ``‿⁀⁔``) and Unicode dash/dot/sign variants — the char class
    that binds a token to a neighbor with no rendered boundary. A
    ``_LOOKALIKE_FOLD`` entry decides first — some lookalikes are ``\\w``
    themselves (Lm letters like ``ˊ``) but render as their ASCII punct
    target, so their class is the target's, not the codepoint's."""
    look = _LOOKALIKE_FOLD.get(ch)
    if look is not None:
        return look in "._+-" or look in _GLUE_EXTRA
    if ch.isalnum() or ch in "._+-" or unicodedata.category(ch) == "Pc":
        return True
    if ch in _GLUE_EXTRA:
        return True
    folded = unicodedata.normalize("NFKC", ch)
    return folded in "._+-" or folded in _GLUE_EXTRA


def is_punct_glue(ch: str) -> bool:
    """``_GLUE_EXTRA`` membership only — the punct-shaped glue chars
    (dot/dash/tilde/ellipsis/slash variants) that render like prose
    punctuation. Unlike ``is_word_glue`` this excludes word chars and
    the Pc tie class, so a trailing punct-glue can still delimit."""
    look = _LOOKALIKE_FOLD.get(ch)
    if look is not None:
        return look in _GLUE_EXTRA or look == "."
    if ch in _GLUE_EXTRA:
        return True
    return unicodedata.normalize("NFKC", ch) in _GLUE_EXTRA


def strip_format_chars(text: str) -> str:
    """Remove invisible chars (Cf/Mn/Me/non-printing C*) from ``text``.

    The stripped text is what a reader sees — comparisons, attestation
    and identity checks must evaluate it, not the raw bytes. Mc spacing
    marks are kept: they render visibly."""
    return "".join(ch for ch in text if not is_stripped_char(ch))


def safe_warn(message: str, stacklevel: int = 3) -> None:
    """Emit a warning that cannot propagate as an exception under
    ``python -W error`` — audit/dispatch/corpus-skip paths must never
    raise."""
    try:
        warnings.warn(message, RuntimeWarning, stacklevel=stacklevel)
    except Exception:
        try:
            if sys.stderr is not None:
                sys.stderr.write(f"warning: {message}\n")
        except (OSError, ValueError):
            pass


def atomic_write_text(
    output_path: Path,
    content: str,
    *,
    prefix: str = ".scigraph-",
    create_parents: bool = False,
) -> None:
    """Atomically write UTF-8 text to ``output_path`` via NamedTemporaryFile + os.replace."""
    if output_path.exists() and output_path.is_dir():
        raise IsADirectoryError(f"Output path is a directory: {output_path}")
    if create_parents:
        output_path.parent.mkdir(parents=True, exist_ok=True)
    elif not output_path.parent.exists():
        raise FileNotFoundError(f"Parent directory does not exist: {output_path.parent}")

    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            delete=False,
            prefix=prefix,
            suffix=".tmp",
        ) as handle:
            tmp_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, output_path)
    except BaseException:
        if tmp_name is not None and os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def append_jsonl(path: Path, text: str) -> None:
    """Append JSONL content durably, repairing a torn tail first.

    ``text`` may contain multiple lines; it is written in a single ``write``
    so multi-record batches keep their append atomicity. If the file exists
    and does not end with a newline (a crash mid-append left a partial
    line), a newline is written before the new content so the torn
    fragment stays a standalone malformed line instead of corrupting the
    first appended record.
    """
    needs_newline = False
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as probe:
            probe.seek(-1, os.SEEK_END)
            needs_newline = probe.read(1) != b"\n"
    with path.open("a", encoding="utf-8") as handle:
        if needs_newline:
            handle.write("\n")
        handle.write(text if text.endswith("\n") else text + "\n")
        handle.flush()
        os.fsync(handle.fileno())
