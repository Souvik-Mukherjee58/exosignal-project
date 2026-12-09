"""Ground-truth formulation for exoplanet spectroscopic follow-up targets.

Implements published astronomical ground truth:
1. Transmission Spectroscopy Metric (TSM) - Kempton et al. (2018), PASP 130:114401.
2. Emission Spectroscopy Metric (ESM) - Kempton et al. (2018).
3. NASA / STScI Approved JWST Cycle 1, 2, and 3 Atmospheric Characterization Programs.
4. Empirical mass-radius relations for missing masses (see estimate_planet_mass for a known defect).
"""

import importlib.util
from pathlib import Path
from typing import Any, Optional, Set

import numpy as np
import pandas as pd

from app.config import settings
from app.ml.transmission_metrics import (
    calculate_esm as calculate_esm,
)
from app.ml.transmission_metrics import (
    calculate_esm_vectorized as calculate_esm_vectorized,
)
from app.ml.transmission_metrics import (
    calculate_tsm as calculate_tsm,
)
from app.ml.transmission_metrics import (
    calculate_tsm_vectorized as calculate_tsm_vectorized,
)
from app.ml.transmission_metrics import (  # moved to app.ml.transmission_metrics; re-exported here, callers unchanged
    estimate_planet_mass as estimate_planet_mass,
)
from app.ml.transmission_metrics import (
    estimate_planet_mass_vectorized as estimate_planet_mass_vectorized,
)
from app.ml.transmission_metrics import (
    get_kempton_size_class_and_threshold as get_kempton_size_class_and_threshold,
)
from app.ml.transmission_metrics import (
    get_kempton_size_class_and_threshold_vectorized as get_kempton_size_class_and_threshold_vectorized,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REVIEW_LOG = REPO_ROOT / "reports" / "LABEL_REVIEW.md"
REVIEW_RULES = REPO_ROOT / "scripts" / "check_data_integrity.py"
LIVE_REFERENCE = REPO_ROOT / "backend" / "data" / "reference" / "jwst_transmission_targets.csv"
TEST_FIXTURES = REPO_ROOT / "backend" / "tests" / "fixtures"


def approved_in_review_log(df: pd.DataFrame) -> pd.Series:
    """Which rows have an approval in reports/LABEL_REVIEW.md that no rejection overrides.

    The rules are those of scripts/check_data_integrity.py (one implementation). If the log or the rules are not available,
    nothing counts as approved.
    """
    none = pd.Series(False, index=df.index)
    if df.empty or "program_id" not in df.columns or not REVIEW_LOG.exists() or not REVIEW_RULES.exists():
        return none
    spec = importlib.util.spec_from_file_location("exosignal_review_rules", REVIEW_RULES)
    if spec is None or spec.loader is None:
        return none
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    text = REVIEW_LOG.read_text(encoding="utf-8", errors="replace")

    def program(value: Any) -> str:  # pandas reads '1366' as 1366.0 when another row has no program
        s = "" if pd.isna(value) else str(value).strip()
        return s[:-2] if s.endswith(".0") and s[:-2].isdigit() else s

    return pd.Series(
        [
            bool(pid := program(p)) and rules.has_approval_row(text, str(name), pid)
            for name, p in zip(df["planet_name"], df["program_id"], strict=True)
        ],
        index=df.index,
        dtype=bool,
    )


def load_jwst_transmission_targets(reference_path: Optional[str | Path] = None) -> pd.DataFrame:
    """Load JWST transmission targets reference catalog using application settings."""
    if reference_path:
        csv_path = Path(reference_path)
    else:
        csv_path = settings.get_jwst_targets_path()

    if csv_path.exists():
        return pd.read_csv(csv_path)
    return pd.DataFrame(columns=["planet_name", "program_id", "cycle", "mode", "source_url"])


_WARNED_UNVERIFIED: bool = False


def print_unverified_targets_warning(unverified_df: pd.DataFrame) -> None:
    """Print warning listing unverified rows in jwst_transmission_targets.csv."""
    global _WARNED_UNVERIFIED
    if _WARNED_UNVERIFIED:
        return
    _WARNED_UNVERIFIED = True

    width = 80
    border = "#" * width
    lines = [
        "",
        border,
        " [LOUD WARNING] UNVERIFIED JWST REFERENCE TARGETS DETECTED ".center(width, "#"),
        border,
        f" The reference catalog contains {len(unverified_df)} unverified or non-transmission rows.",
        " Labels use ONLY rows with: verified == True AND observation_type == 'transmission'.",
        " Until reviewed and marked verified=True, these targets are excluded from labels.",
        "",
        " Unverified / Pending Review Rows:",
    ]
    pnames = unverified_df.get("planet_name", pd.Series(["Unknown"] * len(unverified_df))).astype(str)
    raw_pids = unverified_df.get("program_id", pd.Series(["N/A"] * len(unverified_df)))
    obs_types = unverified_df.get("observation_type", pd.Series(["unknown"] * len(unverified_df))).astype(str)
    verified_vals = unverified_df.get("verified", pd.Series([False] * len(unverified_df))).astype(str)

    for pname, raw_pid, obs, ver in zip(pnames, raw_pids, obs_types, verified_vals):
        if pd.isna(raw_pid) or str(raw_pid).strip() == "" or str(raw_pid).lower() == "nan":
            pid = "N/A"
        else:
            pid = str(int(float(raw_pid))) if str(raw_pid).replace(".", "", 1).isdigit() else str(raw_pid).strip()
        lines.append(f"   * {pname:<16} | Program: {pid:<6} | Type: {obs:<14} | Verified: {ver}")
    lines.extend(
        [
            "",
            " Action Required: Review reports/jwst_reference_verification.csv and set",
            " record every decision with scripts/review_labels.py (verified=True alone is not enough).",
            border,
            "",
        ]
    )
    print("\n".join(lines))


def get_verified_jwst_targets(reference_path: Optional[str | Path] = None) -> Set[str]:
    """
    Get set of verified JWST transmission targets.
    Excludes non-transiting planets and unverified entries with empty program_id (marked with TODO).

    'verified=True' in the CSV is not enough: the row also needs its approval in the review log. Only a file that the caller
    names explicitly (and that is not the live file) and the test fixtures are exempt; those labels are not human-verified.
    """
    df = load_jwst_transmission_targets(reference_path)
    if df.empty or "planet_name" not in df.columns:
        return set()

    def _parse_bool(val: Any) -> bool:
        if pd.isna(val):
            return False
        if isinstance(val, bool):
            return val
        s = str(val).strip().lower()
        return s in ("true", "1", "yes", "t")

    if "verified" not in df.columns or "observation_type" not in df.columns:
        raise ValueError(
            "Reference catalog is missing required columns 'verified' and/or 'observation_type'. "
            "Please update backend/data/reference/jwst_transmission_targets.csv."
        )

    is_verified = df["verified"].apply(_parse_bool)
    is_transmission = df["observation_type"].astype(str).str.strip().str.lower() == "transmission"
    verified_mask = is_verified & is_transmission
    source = Path(reference_path) if reference_path else settings.get_jwst_targets_path()
    source = source.resolve()
    exempt = source.is_relative_to(TEST_FIXTURES) or (bool(reference_path) and source != LIVE_REFERENCE.resolve())
    if not exempt and verified_mask.any():
        verified_mask &= approved_in_review_log(df)

    unverified_df = df[~verified_mask]
    if len(unverified_df) > 0:
        print_unverified_targets_warning(unverified_df)

    verified_planets = df[verified_mask]["planet_name"].astype(str).str.strip().tolist()
    return set(verified_planets)


# Backward-compatible reference to verified JWST targets loaded from reference CSV
CONFIRMED_JWST_ATMOSPHERIC_TARGETS: Set[str] = get_verified_jwst_targets()


def generate_ground_truth_labels(df: pd.DataFrame, reference_path: Optional[str | Path] = None) -> pd.DataFrame:
    """
    Generate ground-truth relevance labels for exoplanet spectroscopic follow-up targets.

    Labels are strictly JWST-membership-based:
    - already_observed_jwst: Boolean flag indicating verified approved JWST transmission program
    - is_jwst_target: Boolean flag (synonymous with already_observed_jwst)
    - ground_truth_binary: Binary label (1 if in a verified JWST transmission program, 0 otherwise)
    - ground_truth_graded: Relevance grade (3 for verified JWST program targets, 0 otherwise)
    - kempton_size_class: Kempton et al. (2018) physical regime
    - tsm_threshold: Recommended Kempton et al. (2018) threshold for target selection

    All metrics are computed using vectorized numpy/pandas operations.
    """
    df = df.copy()
    verified_jwst_targets = get_verified_jwst_targets(reference_path)

    r = pd.to_numeric(df.get("planet_radius", pd.Series(np.nan, index=df.index)), errors="coerce")
    m = pd.to_numeric(df.get("planet_mass", pd.Series(np.nan, index=df.index)), errors="coerce")
    teq = pd.to_numeric(df.get("equilibrium_temperature", pd.Series(np.nan, index=df.index)), errors="coerce")
    r_star = pd.to_numeric(df.get("stellar_radius", pd.Series(np.nan, index=df.index)), errors="coerce")
    t_star = pd.to_numeric(df.get("stellar_effective_temperature", pd.Series(np.nan, index=df.index)), errors="coerce")
    jmag = pd.to_numeric(df.get("j_magnitude", pd.Series(np.nan, index=df.index)), errors="coerce")
    kmag = pd.to_numeric(df.get("k_magnitude", pd.Series(np.nan, index=df.index)), errors="coerce")

    p_names = (
        df["planet_name"].fillna("").astype(str).str.strip()
        if "planet_name" in df.columns
        else pd.Series("", index=df.index)
    )
    is_jwst = p_names.isin(verified_jwst_targets).to_numpy()

    # Vectorized calculations
    tsm_values = calculate_tsm_vectorized(r, m, teq, r_star, jmag, kmag)
    esm_values = calculate_esm_vectorized(r, teq, t_star, r_star, kmag)
    size_classes, tsm_thresholds = get_kempton_size_class_and_threshold_vectorized(r)

    df["tsm"] = tsm_values
    df["esm"] = esm_values
    df["is_jwst_target"] = is_jwst
    df["already_observed_jwst"] = is_jwst
    df["kempton_size_class"] = size_classes
    df["tsm_threshold"] = tsm_thresholds

    # Labels are strictly JWST-membership-based (TSM is never used in the label)
    df["ground_truth_binary"] = np.where(is_jwst, 1, 0)
    df["ground_truth_graded"] = np.where(is_jwst, 3, 0)

    return df
