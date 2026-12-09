"""Atomic file primitives of the model registry (docs/adr/0008-registry-transactions.md).

Every registry file is written through atomic_write_text(): a private temporary file in the same directory,
fsync, os.replace, then (POSIX) fsync of the directory. Reads go through _read_text().
"""

import enum
import logging
import os
import stat
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

NEW_FILE_MODE = 0o644  # a new file is readable like a normal checkout (git stores these files as 100644)

# Windows refuses to replace a file that another process holds open; only the rename is retried.
_REPLACE_RETRY_DELAYS = (0.02, 0.05, 0.1, 0.2, 0.4)
# Windows also refuses to OPEN a file while it is being replaced ("delete pending"); only the open is retried.
# Five attempts in all: four waits from the same backoff.
_OPEN_RETRY_DELAYS = _REPLACE_RETRY_DELAYS[:4]


class WriteOutcome(enum.Enum):
    SYNCED = "synced"  # replaced; on POSIX the directory entry was fsynced
    UNSYNCED = "unsynced"  # replaced (the new content is in place), but the rename is not known to be durable


def _replace(src: Path, dst: Path) -> None:
    """os.replace, retried only for the Windows PermissionError raised while a reader holds the target open."""
    for delay in (*_REPLACE_RETRY_DELAYS, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)


def _fsync_dir(directory: Path) -> None:
    """Make a rename in `directory` durable (POSIX). Windows cannot open a directory for fsync."""
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_text(path: Path) -> str:
    """Read a file that is replaced atomically.

    Windows: while os.replace swaps the file, opening it fails with PermissionError for a moment; only that
    open is retried (at most 5 attempts), then the last PermissionError propagates. Nothing else is retried:
    not other errors, not reading, not parsing. POSIX: one attempt (a rename never blocks an open there).
    """
    for delay in (*_OPEN_RETRY_DELAYS, None):
        try:
            f = open(path, "r", encoding="utf-8")
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)
            continue
        with f:
            return f.read()
    raise AssertionError("unreachable")  # the last attempt returns or raises


def _holds(path: Path, data: str) -> bool:
    try:
        return _read_text(path) == data
    except OSError:
        return False


def atomic_write_text(path: Path, data: str) -> WriteOutcome:
    """Replace `path` with `data` atomically. Readers see the old or the new file, never a mix.

    Raises only when the target does NOT hold the new content (nothing was committed). Once the target holds
    it, the write is committed: a failed directory fsync is reported as UNSYNCED, never as an error.
    """
    directory = path.parent
    try:
        mode = stat.S_IMODE(path.stat().st_mode)  # keep the target's permissions
    except FileNotFoundError:
        mode = NEW_FILE_MODE
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f"{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    # Phase A (prepare): nothing visible changes; any failure removes the private temporary file.
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
            f.flush()
            os.chmod(tmp, mode)  # mkstemp creates 0600; the target must stay readable by its readers
            os.fsync(f.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # Phase B (switch): the outcome of a failed rename is checked, not assumed.
    try:
        _replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        if not _holds(path, data):
            raise
        logger.warning("Replacing %s reported an error, but it holds the new content: committed", path.name)
        return WriteOutcome.UNSYNCED
    # Phase C (sync): the new content is in place; a failure here cannot undo that.
    try:
        _fsync_dir(directory)
    except OSError:
        logger.warning("Wrote %s, but could not fsync its directory: durability unconfirmed", path.name, exc_info=True)
        return WriteOutcome.UNSYNCED
    return WriteOutcome.SYNCED
