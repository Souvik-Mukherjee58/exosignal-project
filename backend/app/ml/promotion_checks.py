"""What a version must satisfy to be registered (docs/design/d2-safe-promotion.md, F1).

A version whose model or parquet file is missing can never be served (ADR 0009), so it is refused before anything is
written.
"""

from pathlib import Path
from typing import Dict


class RegistrationRefused(ValueError):
    """A version cannot be registered: a file it names is missing. Nothing was written."""


def refuse_missing_files(version: str, files: Dict[str, Path]) -> None:
    """RegistrationRefused unless every file (role -> path) exists: a version without them can never be served."""
    for role, path in files.items():
        if not path.is_file():
            raise RegistrationRefused(f"Cannot register '{version}': its {role} file {path} does not exist")
