"""Unit tests for shared atomic file I/O utilities."""

from __future__ import annotations

import os
import warnings
from pathlib import Path

import pytest

from scigraph.io_utils import atomic_write_text, safe_warn


def test_atomic_write_text_writes_and_overwrites_utf8(tmp_path: Path) -> None:
    target = tmp_path / "output.txt"
    atomic_write_text(target, "hello αβγ\n")
    assert target.read_text(encoding="utf-8") == "hello αβγ\n"

    atomic_write_text(target, "updated\n")
    assert target.read_text(encoding="utf-8") == "updated\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_text_raises_is_a_directory_error(tmp_path: Path) -> None:
    directory = tmp_path / "existing_dir"
    directory.mkdir()

    with pytest.raises(IsADirectoryError):
        atomic_write_text(directory, "content")


def test_atomic_write_text_raises_file_not_found_when_parent_missing(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "nested" / "output.txt"

    with pytest.raises(FileNotFoundError):
        atomic_write_text(target, "content")

    assert not target.parent.exists()


def test_atomic_write_text_create_parents_creates_directories(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "output.txt"
    atomic_write_text(target, "nested ok\n", prefix=".custom-", create_parents=True)

    assert target.read_text(encoding="utf-8") == "nested ok\n"
    assert list(target.parent.glob("*.tmp")) == []


def test_atomic_write_text_cleans_up_temp_file_on_replace_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "output.txt"
    target.write_text("original", encoding="utf-8")

    def _failing_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("scigraph.io_utils.os.replace", _failing_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        atomic_write_text(target, "new content", prefix=".test-")

    assert target.read_text(encoding="utf-8") == "original"
    assert list(tmp_path.glob("*.tmp")) == []


def test_safe_warn_emits_runtime_warning() -> None:
    # Value: protects=corpus-skip/audit/dispatch diagnostics stay visible as
    # RuntimeWarning on the normal path; fails_when=safe_warn stops emitting
    # a warning entirely (silent skip) or uses a non-RuntimeWarning category
    # callers cannot filter; why_new=test_io_utils only covered
    # atomic_write_text — safe_warn had zero direct coverage;
    # seam=none; no_claim=does not assert stacklevel attribution.
    with pytest.warns(RuntimeWarning, match="corpus file skipped"):
        safe_warn("corpus file skipped")


def test_safe_warn_never_raises_under_warnings_as_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Value: protects=the audit/dispatch/corpus-skip contract — under
    # `python -W error` warnings.warn raises, and safe_warn must degrade to a
    # stderr line instead of propagating (those call sites cannot raise);
    # fails_when=the except-fallback is removed or the stderr write itself
    # raises; why_new=no test ran safe_warn with warnings promoted to errors;
    # seam=none; no_claim=does not simulate stderr being unavailable (the
    # inner except-pass branch).
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        safe_warn("dispatch target unreachable")
    captured = capsys.readouterr()
    assert "warning: dispatch target unreachable" in captured.err


def test_safe_warn_silent_when_stderr_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Value: protects=the last-resort contract — when warnings are errors
    # AND stderr is gone (daemonized/closed interpreter), safe_warn must
    # still not raise; fails_when=the inner except-pass branch is removed
    # or sys.stderr=None crashes the fallback; why_new=the -W error test
    # leaves stderr functional — the dead-stderr branch was uncovered;
    # seam=none; no_claim=does not cover a stderr.write raising OSError.
    class _DeadStderr:
        def write(self, text: str) -> int:
            raise OSError("stderr gone")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        monkeypatch.setattr("sys.stderr", None)
        safe_warn("nowhere to write")
        monkeypatch.setattr("sys.stderr", _DeadStderr())
        safe_warn("still nowhere to write")
