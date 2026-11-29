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


def is_stripped_char(ch: str) -> bool:
    """Zero-advance chars: format controls (Cf — ZWSP, word joiner, BOM)
    and non-spacing/enclosing marks (Mn/Me — accents rendered on a
    neighbor). Spacing marks (Mc) are excluded: they carry their own
    visible glyph."""
    return unicodedata.category(ch) in _STRIPPED_CATEGORIES


def is_format_or_mark(ch: str) -> bool:
    """Any format control or combining mark (Cf/Mn/Mc/Me). All marks
    render on the neighboring cluster — boundary glue checks must not
    count them as boundaries even though Mc spacing marks keep their own
    glyph and are not stripped from compared text."""
    return unicodedata.category(ch) in _MARK_CATEGORIES


def strip_format_chars(text: str) -> str:
    """Remove zero-advance chars (Cf/Mn/Me) from ``text``.

    These chars contribute no glyph a reader sees — the stripped text is
    what comparisons/attestation must evaluate. Mc spacing marks are
    kept: they render visibly."""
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
        except Exception:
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
