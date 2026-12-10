"""What a version must satisfy to be registered or made active (docs/design/d2-safe-promotion.md, F1 and F2).

Promotion refuses any version that serving would refuse at startup (ADR 0009/0010), and any version whose files no
longer match the SHA-256 recorded when it was registered. Both checks run under the registry lock, before any write.
"""

from pathlib import Path
from typing import Any, Dict

from app.artifacts import ArtifactResolutionError, resolve_artifact_version, verify_required_pickles
from app.integrity import ArtifactIntegrityError, parse_sha256, sha256_file

PARQUET_FILE = "planets.parquet"


class RegistrationRefused(ValueError):
    """A version cannot be registered: a file it names is missing. Nothing was written."""


class PromotionRefused(ValueError):
    """A version cannot be made active: serving would refuse it, or its files changed. Nothing was written."""


def refuse_missing_files(version: str, files: Dict[str, Path]) -> None:
    """RegistrationRefused unless every file (role -> path) exists: a version without them can never be served."""
    for role, path in files.items():
        if not path.is_file():
            raise RegistrationRefused(f"Cannot register '{version}': its {role} file {path} does not exist")


def check_promotable(artifacts_dir: Path, version: str, entry: Dict[str, Any]) -> None:
    """PromotionRefused if serving would refuse `version`, or if its parquet catalog changed since registration.

    The model goes through the same checks as startup (its file, its recorded SHA-256, a re-hash); the parquet
    catalog, which startup does not hash, is re-hashed against the SHA-256 in `entry`.
    """
    try:
        verify_required_pickles(resolve_artifact_version(artifacts_dir, version))
    except (ArtifactResolutionError, ArtifactIntegrityError) as error:
        raise PromotionRefused(f"Cannot promote '{version}': {error}") from error
    record = entry.get("artifacts", {}).get("parquet")
    expected = parse_sha256(record.get("sha256") if isinstance(record, dict) else None)
    if expected is None:
        raise PromotionRefused(
            f"Cannot promote '{version}': registry_entry.json records no well-formed SHA-256 for {PARQUET_FILE}"
        )
    actual = sha256_file(artifacts_dir / version / PARQUET_FILE)
    if actual != expected:
        raise PromotionRefused(
            f"Cannot promote '{version}': the SHA-256 of {PARQUET_FILE} is {actual[:12]}..., "
            f"but {expected[:12]}... was registered"
        )
