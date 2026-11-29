"""Shared atomic file I/O utilities for SciGraph."""

from __future__ import annotations

import os
import sys
import tempfile
import unicodedata
import warnings
from pathlib import Path

_FORMAT_CATEGORIES = frozenset({"Cf", "Mn", "Mc", "Me"})


def is_format_or_mark(ch: str) -> bool:
    """True for chars that contribute no standalone token character:
    Unicode format controls (Cf — ZWSP, word joiner, BOM) and combining
    marks (Mn/Mc/Me — accents/signs rendered on a neighbor)."""
    return unicodedata.category(ch) in _FORMAT_CATEGORIES


def strip_format_chars(text: str) -> str:
    """Remove format chars and combining marks from ``text``.

    These chars are invisible render hints or ornaments on a neighbor —
    stripped text is what a reader actually sees, so identity/boundary
    checks must run against it."""
    return "".join(ch for ch in text if not is_format_or_mark(ch))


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
