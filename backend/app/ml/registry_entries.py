"""The committed per-version metadata (artifacts/<version>/registry_entry.json) that register_version writes."""

import datetime
import platform
from pathlib import Path
from typing import Any, Dict, Optional

from app.integrity import sha256_file
from app.ml.promotion_checks import refuse_missing_files
from app.ml.registry_reads import VERSION_PATTERN


def _file_record(path: Path) -> Dict[str, Any]:
    return {"path": str(path), "sha256": sha256_file(path), "size_bytes": path.stat().st_size}


def build_entry(
    version: str,
    model_file: Path,
    parquet_file: Path,
    training_config: Dict[str, Any],
    evaluation_metrics: Dict[str, Any],
    dataset_stats: Optional[Dict[str, Any]],
    notes: str,
) -> Dict[str, Any]:
    """The entry for `version`: provenance, metrics and the SHA-256 of both files (which must exist)."""
    return {
        "version": version,
        "registered_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "status": "registered",
        "artifacts": {"model": _file_record(model_file), "parquet": _file_record(parquet_file)},
        "training": training_config,
        "evaluation": evaluation_metrics,
        "dataset": dataset_stats or {},
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.system(),  # no host name or exact build: the entry is committed
        },
        "notes": notes,
    }


def prepare_entry(
    version_dir: Path,
    version: str,
    model_file: Path,
    parquet_file: Path,
    training_config: Dict[str, Any],
    evaluation_metrics: Dict[str, Any],
    dataset_stats: Optional[Dict[str, Any]],
    notes: str,
) -> Dict[str, Any]:
    """The entry to register, after the checks that come before any write: the version's directory exists and
    its name is valid (ADR 0008), and both files exist (docs/design/d2-safe-promotion.md, F1)."""
    if not VERSION_PATTERN.fullmatch(version) or not version_dir.is_dir():
        raise ValueError(f"Cannot register '{version}': its artifact directory {version_dir} does not exist")
    refuse_missing_files(version, {"model": model_file, "parquet": parquet_file})
    return build_entry(version, model_file, parquet_file, training_config, evaluation_metrics, dataset_stats, notes)
