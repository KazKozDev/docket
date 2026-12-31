"""Exclusive locks between processes, held on an open file.

The operating system drops the lock when its holder exits, however it exits,
so a killed process never leaves one behind. The lock file itself stays. It
works between processes on one machine; a network file system may not honour it.
"""
from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_POLL_S = 0.02

if sys.platform == "win32":  # pragma: no cover
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


@contextmanager
def try_lock(path: Path) -> Iterator[bool]:
    """Hold the lock on `path` for the block, if nobody else does. Yields
    whether it is held. A second open in the same process counts as another."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        yield _try_lock(fd)
    finally:
        os.close(fd)


@contextmanager
def lock(path: Path) -> Iterator[None]:
    """Wait for the lock on `path` and hold it for the block."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while not _try_lock(fd):
            time.sleep(_POLL_S)
        yield
    finally:
        os.close(fd)


__all__ = ["lock", "try_lock"]
