"""Compare the rankings of two registered versions (docs/design/d2-safe-promotion.md, F6 `registry compare`).

Both versions' planets.parquet are read by planet name; the rank compared is `priority_rank`, the rank serving
falls back to (app/api/mappers.py). Reported: Spearman's rank correlation over the planets both versions rank, the
overlap of their top 10, 25 and 50, and the largest rank moves. PSI per feature joins this in D6.
"""

import math
from pathlib import Path
from typing import Any, Dict

import pandas as pd

KEY = "planet_name"
RANK = "priority_rank"
TOP_K = (10, 25, 50)
MOVES = 10


def load_ranks(artifacts_dir: Path, version: str) -> "pd.Series[float]":
    """The version's rank per planet; planets without a rank are left out. Duplicate planet names are refused."""
    frame = pd.read_parquet(artifacts_dir / version / "planets.parquet", columns=[KEY, RANK]).dropna()
    if frame[KEY].duplicated().any():
        raise ValueError(f"Cannot compare '{version}': its planets.parquet has duplicate {KEY} values")
    return frame.set_index(KEY)[RANK].astype(float)


def compare_rankings(a: "pd.Series[float]", b: "pd.Series[float]") -> Dict[str, Any]:
    """Spearman over the common planets (None if fewer than 2 or a constant ranking), top-k overlap as a share of
    k, and the largest absolute rank moves (ties broken by planet name)."""
    common = sorted(set(a.index) & set(b.index))
    spearman = None
    if len(common) > 1:
        value = float(a[common].corr(b[common], method="spearman"))
        spearman = None if math.isnan(value) else value
    top_a = a.sort_values(kind="mergesort")
    top_b = b.sort_values(kind="mergesort")
    overlap = {f"top_{k}": len(set(top_a.index[:k]) & set(top_b.index[:k])) / k for k in TOP_K}
    moves = sorted(common, key=lambda name: (-abs(b[name] - a[name]), name))[:MOVES]
    return {
        "planets_a": len(a),
        "planets_b": len(b),
        "common_planets": len(common),
        "spearman": spearman,
        "top_k_overlap": overlap,
        "largest_rank_moves": [
            {"planet": name, "rank_a": int(a[name]), "rank_b": int(b[name]), "move": int(b[name] - a[name])}
            for name in moves
        ],
    }


def compare_versions(artifacts_dir: Path, version_a: str, version_b: str) -> Dict[str, Any]:
    result = compare_rankings(load_ranks(artifacts_dir, version_a), load_ranks(artifacts_dir, version_b))
    return {"version_a": version_a, "version_b": version_b, **result}
