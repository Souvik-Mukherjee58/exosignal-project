"""The one place that hashes artifact files, and the one place that unpickles them (docs/adr/0010).

A pickle runs code when it loads, so its bytes are checked against a recorded SHA-256 first. load_verified reads
the file once, hashes those bytes and unpickles those same bytes: nothing can change on disk between the check and
the load. A missing, malformed or different hash means the file is not loaded, with no fallback.

This module imports nothing from the app, so every other module (the registry included) can use it.
"""

import hashlib
import hmac
import io
import re
from pathlib import Path
from typing import Any, Optional, Union

import joblib

_CHUNK_BYTES = 65536
# What the writer produces (hashlib's hexdigest): exactly 64 lowercase hex characters. Anything else is malformed.
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
# How a Git LFS pointer file starts: what a clone holds in place of the data until `git lfs pull`.
_LFS_POINTER_START = b"version https://git-lfs.github.com/spec/"


class ArtifactIntegrityError(Exception):
    """A file's bytes do not match the SHA-256 it is expected to have, or that hash is malformed.

    Messages name the file, never its path, and at most the first 12 characters of a hash.
    """


def sha256_file(path: Union[str, Path]) -> str:
    """The SHA-256 of a file, as 64 lowercase hex characters (read in chunks)."""
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK_BYTES):
            sha.update(chunk)
    return sha.hexdigest()


def is_lfs_pointer(path: Union[str, Path]) -> bool:
    """True if the file is a Git LFS pointer instead of the data it stands for."""
    with open(path, "rb") as f:
        return f.read(len(_LFS_POINTER_START)) == _LFS_POINTER_START


def parse_sha256(value: Any) -> Optional[str]:
    """The value if it is a well-formed SHA-256 (64 lowercase hex characters), else None."""
    return value if isinstance(value, str) and SHA256_PATTERN.fullmatch(value) else None


def _read_bytes(path: Path) -> bytes:
    """Every byte of the file, read once. A seam: tests change the file on disk right after this read."""
    return path.read_bytes()


def _check(name: str, data: bytes, expected: str) -> None:
    actual = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ArtifactIntegrityError(
            f"{name} failed its integrity check: expected SHA-256 {expected[:12]}…, got {actual[:12]}…"
        )


def _expected(name: str, expected_sha256: Any) -> str:
    expected = parse_sha256(expected_sha256)
    if expected is None:
        raise ArtifactIntegrityError(
            f"the expected SHA-256 of {name!r} is malformed (64 lowercase hex characters expected)"
        )
    return expected


def verify_file(path: Union[str, Path], expected_sha256: str) -> None:
    """Raise ArtifactIntegrityError unless the file's bytes have the expected SHA-256. Loads nothing."""
    path = Path(path)
    expected = _expected(path.name, expected_sha256)
    _check(path.name, _read_bytes(path), expected)


def load_verified(path: Union[str, Path], expected_sha256: str) -> Any:
    """Unpickle the file, only if its bytes have the expected SHA-256; the bytes checked are the bytes loaded."""
    path = Path(path)
    expected = _expected(path.name, expected_sha256)
    data = _read_bytes(path)
    _check(path.name, data, expected)
    return joblib.load(io.BytesIO(data))
