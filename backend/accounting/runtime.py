"""OS-level single-instance lock for a local backend database."""

from __future__ import annotations

import os
from pathlib import Path
from typing import BinaryIO


def acquire_instance_lock(path: str | Path) -> BinaryIO:
    """Keep an exclusive lock handle alive for the lifetime of the service process."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError("Another local accounting service already owns this data directory") from exc
    return handle
