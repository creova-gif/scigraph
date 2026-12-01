"""Polling directory watcher for ``scigraph watch``.

Stdlib-only polling (``os.scandir`` + stat size/mtime) — deliberately NOT
inotify/watchdog so the core stays dependency-free and portable. A file is
only ingested once its (size, mtime_ns) signature has been stable for
``stable_scans`` consecutive polls, which filters out files still being
written when they first appear.
"""

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path

# Same suffix set as ``ingest.corpus_loader.load_papers_from_path``.
WATCHED_SUFFIXES = frozenset({".json", ".pdf", ".csv", ".tsv", ".xml"})

FileStamp = tuple[int, int]  # (st_size, st_mtime_ns)


def iter_watch_candidates(directory: Path) -> Iterator[tuple[str, FileStamp]]:
    """Yield ``(name, stamp)`` for top-level supported files in ``directory``.

    Non-recursive by design: drop a file or a flat export directory. Hidden
    entries and unsupported suffixes are skipped. Raises ``OSError`` when the
    directory cannot be listed — callers decide whether that is fatal.
    """
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.is_file(follow_symlinks=False):
                continue
            path = Path(entry.path)
            if path.name.startswith(".") or path.suffix.lower() not in WATCHED_SUFFIXES:
                continue
            stat = entry.stat(follow_symlinks=False)
            yield path.name, (stat.st_size, stat.st_mtime_ns)


class DirWatcher:
    """Tracks file stamps across polls and emits stabilized files.

    ``poll()`` returns the sorted names of files whose stamp has been
    unchanged for at least ``stable_scans`` consecutive observations *and*
    differs from the last ingested stamp. Files that disappear are forgotten;
    a file that reappears with a new stamp is treated as new work.
    """

    def __init__(
        self,
        directory: Path,
        *,
        stable_scans: int = 2,
        lister: Callable[[Path], Iterator[tuple[str, FileStamp]]] | None = None,
    ) -> None:
        if stable_scans < 1:
            raise ValueError("stable_scans must be >= 1")
        self._directory = directory
        self._stable_scans = stable_scans
        self._lister = lister if lister is not None else iter_watch_candidates
        # name -> (stamp, consecutive stable observations)
        self._pending: dict[str, tuple[FileStamp, int]] = {}
        # name -> stamp last handed to the ingester
        self._ingested: dict[str, FileStamp] = {}

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def stable_scans(self) -> int:
        return self._stable_scans

    def poll(self) -> list[str]:
        """One scan; returns names ready for ingest (sorted, deterministic)."""
        current: dict[str, FileStamp] = {}
        for name, stamp in self._lister(self._directory):
            current[name] = stamp

        ready: list[str] = []
        for name, stamp in current.items():
            if stamp == self._ingested.get(name):
                self._pending.pop(name, None)
                continue
            prev_stamp, prev_count = self._pending.get(name, (stamp, 0))
            count = prev_count + 1 if prev_stamp == stamp else 1
            if count >= self._stable_scans:
                ready.append(name)
                self._ingested[name] = stamp
                self._pending.pop(name, None)
            else:
                self._pending[name] = (stamp, count)

        # Forget vanished files so a later re-creation is treated as new.
        for name in list(self._pending):
            if name not in current:
                del self._pending[name]
        for name in list(self._ingested):
            if name not in current:
                del self._ingested[name]
        return sorted(ready)


def run_dir_watch(
    directory: Path,
    ingest_batch: Callable[[list[Path]], int],
    *,
    interval_seconds: float = 2.0,
    once: bool = False,
    stable_scans: int = 2,
    sleeper: Callable[[float], None] = time.sleep,
    on_event: Callable[[str], None] | None = None,
) -> int:
    """Poll ``directory`` and call ``ingest_batch`` on each stabilized batch.

    ``ingest_batch`` receives sorted ``Path``s and returns the number of
    papers ingested; it owns its own error handling/logging contract — this
    loop only reports watcher-level events via ``on_event``. Returns 0 on
    clean exit or Ctrl-C; propagates ``OSError`` from a missing directory.
    """
    watcher = DirWatcher(directory, stable_scans=stable_scans)
    emit = on_event if on_event is not None else (lambda _msg: None)

    if once:
        polls = 0
        while polls < stable_scans:
            ready = watcher.poll()
            polls += 1
            if ready:
                ingest_batch([directory / name for name in ready])
            if polls < stable_scans:
                sleeper(interval_seconds)
        return 0

    while True:
        try:
            ready = watcher.poll()
        except KeyboardInterrupt:
            emit("watch stopped")
            return 0
        if ready:
            ingest_batch([directory / name for name in ready])
        try:
            sleeper(interval_seconds)
        except KeyboardInterrupt:
            emit("watch stopped")
            return 0
