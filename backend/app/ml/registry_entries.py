"""The committed per-version metadata (artifacts/<version>/registry_entry.json) that register_version writes."""

import datetime
import platform
from pathlib import Path
from typing import Any, Dict, Optional

from app.integrity import sha256_file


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
