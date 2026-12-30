"""The served catalog's one declared schema, checked once when the catalog loads (docs/adr/0011).

The names, order and types below are those of the committed planets.parquet (v1_2026-10-29), read with pyarrow, plus
three optional columns (_OPTIONAL_FIELDS). Every listed column except those is required: an artifact that lacks one,
holds one of another type, or holds a column not listed here is refused, and the app does not start. There is no
fallback from one column to another, and no renaming: no artifact uses an older name (ADR 0011).

Some quantities are stored twice under two names (DUPLICATE_GROUPS): the builder writes the same values to both.
Both stay required, because the API returns both fields, and they must agree row for row. Readers use the first name
of each group, the canonical one.

The file declares every column nullable (pandas writes it so); the schema keeps that, except planet_name, which must
be present, non-null and unique on every row: it is how a planet is looked up.
"""

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc

_COMPONENTS = pa.struct(
    [
        ("planetary_relevance", pa.float64()),
        ("stellar_characteristics", pa.float64()),
        ("observational_accessibility", pa.float64()),
        ("data_quality", pa.float64()),
        ("anomaly_score", pa.float64()),
        ("final_score", pa.float64()),
    ]
)

_S, _D, _I, _B = pa.string(), pa.float64(), pa.int64(), pa.bool_()

# (name, type) in the order of the committed catalog. Ranks are doubles so that an unranked planet can be null.
_REQUIRED_FIELDS: List[Tuple[str, pa.DataType]] = [
    ("planet_name", _S),
    ("planet_radius", _D),
    ("planet_mass", _D),
    ("orbital_period", _D),
    ("semi_major_axis", _D),
    ("equilibrium_temperature", _D),
    ("eccentricity", _D),
    ("stellar_effective_temperature", _D),
    ("stellar_radius", _D),
    ("stellar_mass", _D),
    ("stellar_metallicity", _D),
    ("st_lum_log10", _D),
    ("distance", _D),
    ("j_magnitude", _D),
    ("k_magnitude", _D),
    ("discovery_method", _S),
    ("discovery_year", _I),
    ("tran_flag", _I),
    ("stellar_luminosity", _D),
    ("distance_ly", _D),
    ("hostname", _S),
    ("stellar_name", _S),
    ("is_transiting", _B),
    ("eligible_for_transmission", _B),
    ("exclusion_reason", _S),
    ("earth_similarity", _D),
    ("hz_status", _S),
    ("hz_inner_edge", _D),
    ("hz_outer_edge", _D),
    ("insolation_flux", _D),
    ("hz_data_available", _B),
    ("distance_score", _D),
    ("brightness_score", _D),
    ("transit_detectability", _D),
    ("observational_accessibility", _D),
    ("data_quality", _D),
    ("anomaly_score_if", _D),
    ("anomaly_score_lof", _D),
    ("anomaly_score", _D),
    ("planetary_relevance", _D),
    ("stellar_characteristics", _D),
    ("planetary_relevance_score", _D),
    ("observational_accessibility_score", _D),
    ("stellar_characteristics_score", _D),
    ("data_quality_score", _D),
    ("anomaly_score_normalized", _D),
    ("target_priority_score", _D),
    ("priority_components", _COMPONENTS),
    ("tsm", _D),
    ("esm", _D),
    ("is_jwst_target", _B),
    ("already_observed_jwst", _B),
    ("kempton_size_class", _S),
    ("tsm_threshold", _D),
    ("ground_truth_binary", _I),
    ("ground_truth_graded", _I),
    ("in_sample_priority_score", _D),
    ("oof_raw_score", _D),
    ("oof_priority_score", _D),
    ("priority_score", _D),
    ("ml_priority_score", _D),
    ("ml_rank", _D),
    ("oof_ml_rank", _D),
    ("priority_rank", _D),
    ("unobserved_rank", _D),
    ("heuristic_rank", _D),
    ("rank_delta", _D),
    ("percentile_rank", _D),
    ("percentile_rank_string", _S),
    ("heuristic_habitability_score", _D),
]

# Optional by design: this build records no mass provenance, and v1_2026-10-29 was built before hz_extrapolated existed.
# The API reports "unknown" (null) without them. A catalog without them gets them as typed all-null columns, so the
# served table always has the full set.
_OPTIONAL_FIELDS: List[Tuple[str, pa.DataType]] = [
    ("mass_source", _S),
    ("mass_is_estimated", _B),
    ("hz_extrapolated", _B),
]

REQUIRED_COLUMNS: Tuple[str, ...] = tuple(name for name, _ in _REQUIRED_FIELDS)
OPTIONAL_COLUMNS: Tuple[str, ...] = tuple(name for name, _ in _OPTIONAL_FIELDS)
NON_NULL_UNIQUE = "planet_name"

CATALOG_SCHEMA = pa.schema(
    [pa.field(name, typ, nullable=name != NON_NULL_UNIQUE) for name, typ in _REQUIRED_FIELDS + _OPTIONAL_FIELDS]
)

# The same quantity under several names; the first is canonical (ADR 0011 says why each). Equal within:
DUPLICATE_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("priority_score", "ml_priority_score"),
    ("priority_rank", "ml_rank", "oof_ml_rank"),
    ("target_priority_score", "heuristic_habitability_score"),
    ("already_observed_jwst", "is_jwst_target"),
)
DUPLICATE_RTOL = 1e-9
DUPLICATE_ATOL = 1e-9


class CatalogSchemaError(RuntimeError):
    """The catalog does not match CATALOG_SCHEMA. Messages name the version and columns, never a path."""


def _differing_rows(first: pd.Series, other: pd.Series) -> pd.Series:
    """Rows where two columns disagree: null equals null, numbers within the tolerance, everything else exactly."""
    both = first.notna() & other.notna()
    if pd.api.types.is_bool_dtype(first) or first.dtype == object:
        different = both & (first.astype(object) != other.astype(object))
    else:
        close = np.isclose(
            first.to_numpy(dtype=float), other.to_numpy(dtype=float), rtol=DUPLICATE_RTOL, atol=DUPLICATE_ATOL
        )
        different = both & ~pd.Series(close, index=first.index)
    return (first.isna() ^ other.isna()) | different


def _check_duplicates(table: pa.Table, version: str) -> None:
    for group in DUPLICATE_GROUPS:
        frame = table.select(list(group)).to_pandas()
        differing = pd.Series(False, index=frame.index)
        for name in group[1:]:
            differing |= _differing_rows(frame[group[0]], frame[name])
        if differing.any():
            raise CatalogSchemaError(
                f"Artifact {version}: the duplicate columns {list(group)} differ on {int(differing.sum())} row(s); "
                "they must hold the same values"
            )


def _check_planet_name(table: pa.Table, version: str) -> None:
    names = table.column(NON_NULL_UNIQUE)
    if names.null_count:
        raise CatalogSchemaError(
            f"Artifact {version}: planet_name is empty on {names.null_count} row(s); every planet needs a name"
        )
    counts = pc.value_counts(names)
    repeated: List[str] = [str(c["values"]) for c in counts.to_pylist() if c["counts"] > 1]
    if repeated:
        raise CatalogSchemaError(
            f"Artifact {version}: planet_name is not unique: {sorted(repeated)[:5]} appear(s) more than once"
        )


def conform_catalog(table: pa.Table, version: str) -> pa.Table:
    """The catalog as CATALOG_SCHEMA declares it (names, order, types, nullability), or CatalogSchemaError.

    Checks, in order: every required column present, no undeclared column, every type as declared, planet_name
    non-null and unique, every duplicate group equal. The optional columns are added as typed all-null columns
    when absent. Values are never changed or converted.
    """
    present = set(table.column_names)
    missing = sorted(set(REQUIRED_COLUMNS) - present)
    if missing:
        raise CatalogSchemaError(f"Artifact {version} lacks required columns {missing}: rebuild it")
    undeclared = sorted(present - set(CATALOG_SCHEMA.names))
    if undeclared:
        raise CatalogSchemaError(f"Artifact {version} has columns the catalog schema does not declare: {undeclared}")
    for field in CATALOG_SCHEMA:
        if field.name in present and table.schema.field(field.name).type != field.type:
            raise CatalogSchemaError(
                f"Artifact {version}: column '{field.name}' has type {table.schema.field(field.name).type}, "
                f"expected {field.type}"
            )
    _check_planet_name(table, version)
    _check_duplicates(table, version)

    columns: Dict[str, pa.ChunkedArray] = {name: table.column(name) for name in table.column_names}
    arrays = [
        columns[field.name] if field.name in columns else pa.chunked_array([pa.nulls(table.num_rows, type=field.type)])
        for field in CATALOG_SCHEMA
    ]
    return pa.Table.from_arrays(arrays, schema=CATALOG_SCHEMA)
