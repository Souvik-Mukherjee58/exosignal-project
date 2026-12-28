"""SHAP-based local explainability and feature attribution engine for ExoSignal.

Implements Linear SHAP (Lundberg & Lee 2017, NeurIPS) for local model interpretability:
1. Exact Linear SHAP feature attributions for regularized Logistic Regression.
2. Additive feature attribution guarantees: sum(SHAP) + Base Value = Predicted Margin (Log-Odds).
3. Calibrated score-space decomposition into positive drivers and negative barriers.
4. Pairwise differential attribution explaining ranking reversals between any two planets.
5. Human-readable physical labels and unit formatting.
"""

import logging
import threading
from pathlib import Path
from typing import Any, Dict, Hashable, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from app.artifacts import ActiveArtifact
from app.ml.explanation_text import (
    FEATURE_METADATA,
    format_plain_english_reason,
)
from app.ml.explanation_views import ExplanationViews
from app.ml.ltr_model import PriorityRanker
from app.ml.model_consistency import ExplanationsUnavailable, ModelConsistencyReport, check_model_matches_catalog
from app.ml.ranker_features import RAW_INPUT_COLUMNS

logger = logging.getLogger(__name__)

MODEL_FILE = "ltr_model.joblib"  # the served model, in the served version's directory

# Features of one planet: scaled model input (shape (1, n)) and raw values. Bounded: the catalog has ~6,000 planets.
FeatureCacheEntry = Tuple[np.ndarray, Dict[str, Any]]
FEATURE_CACHE_MAX_ENTRIES = 20_000


def _feature_key(record: Mapping[str, Any]) -> Optional[Tuple[Hashable, ...]]:
    """The planet's values of every column the feature extractor reads; None if a value is not hashable.

    Missing values (None, NaN, pd.NA) all become None: the extractor treats them alike.
    """
    key = tuple(None if _is_missing(record.get(c)) else record.get(c) for c in RAW_INPUT_COLUMNS)
    try:
        hash(key)
    except TypeError:
        return None
    return key


def _is_missing(value: Any) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # a list or array: not a catalog value
        return False


def get_plain_english_reasons_for_planet(
    planet_data: Dict[str, Any], explainer: Optional["SHAPExplainer"] = None
) -> List[str]:
    """Extract top 3 plain English SHAP reasons for why a planet was prioritized."""
    if explainer is None:
        explainer = SHAPExplainer.get_instance()
    res = explainer.explain_planet(planet_data)
    return res.get("reasons", [])


class SHAPExplainer(ExplanationViews):
    """
    Computes exact instance-level SHAP attributions (Linear SHAP for the logistic regression; TreeSHAP only for tree models).
    """

    _instance: Optional["SHAPExplainer"] = None
    _lock = threading.Lock()
    # The explainer of the version served before a reload: requests that started on that version still need it.
    _previous: Optional["SHAPExplainer"] = None
    # Set when the check found that a version's model is not the served one: its explanations stay off.
    _unavailable: Optional[ExplanationsUnavailable] = None
    _unavailable_artifact: Optional[ActiveArtifact] = None

    def __init__(self) -> None:
        # The served version's model and its recorded SHA-256, from the one resolved version (docs/adr/0010).
        artifact = self._served_artifact()
        self.artifact = artifact
        self.model_path: Path = artifact.file(MODEL_FILE)
        self.consistency: Optional[ModelConsistencyReport] = None
        self.ltr_model = PriorityRanker.load(self.model_path, expected_sha256=artifact.expected_sha256(MODEL_FILE))
        self.feature_names = self.ltr_model.feature_extractor.feature_names
        # Features per planet input: the per-row pandas path costs ~9 ms, a lookup ~0.01 ms.
        self._feature_cache: Dict[Tuple[Hashable, ...], FeatureCacheEntry] = {}

    def _features(self, planet: Mapping[str, Any]) -> FeatureCacheEntry:
        """Scaled and raw features of one planet, computed by RankerFeatureExtractor (cached by input values)."""
        key = _feature_key(planet)
        entry = self._feature_cache.get(key) if key is not None else None
        if entry is None:
            entry = self.ltr_model.feature_extractor.transform_single(planet)
            if key is not None and len(self._feature_cache) < FEATURE_CACHE_MAX_ENTRIES:
                self._feature_cache[key] = entry
        return entry[0].copy(), dict(entry[1])  # callers get their own copies

    def warm_feature_cache(self, catalog: pd.DataFrame) -> int:
        """Compute the features of a whole catalog in one vectorized transform; returns the number cached."""
        X, raw = self.ltr_model.feature_extractor.transform_with_raw(catalog)
        raw_records = raw.to_dict(orient="records")
        for i, record in enumerate(catalog.to_dict(orient="records")):
            key = _feature_key(record)
            if key is None or len(self._feature_cache) >= FEATURE_CACHE_MAX_ENTRIES:
                continue
            self._feature_cache[key] = (X[i : i + 1], raw_records[i])
        return len(self._feature_cache)

    @classmethod
    def get_instance(cls) -> "SHAPExplainer":
        """The explainer of the served model, verified once against the served catalog.

        Raises ExplanationsUnavailable when the model is not, or cannot be shown to be, the model that scored
        the catalog. Nothing is kept in that case: no explainer instance, no cached features; the failure is
        remembered, so every later call reports it without loading the model again.

        "Served" is the version of the caller's engine: after a reload, each request gets the explainer of the
        version it started on.
        """
        from app.services.query_engine import CatalogQueryEngine

        with cls._lock, CatalogQueryEngine.pinned():
            served = cls._served_artifact()
            for loaded in (cls._instance, cls._previous):
                if loaded is not None and loaded.artifact == served:
                    return loaded
            if cls._unavailable is not None and cls._unavailable_artifact == served:
                raise cls._unavailable
            explainer = cls()
            explainer._verify_against_served_catalog()  # raises before the instance is published
            cls._previous, cls._instance = cls._instance, explainer
            return explainer

    def _verify_against_served_catalog(self) -> None:
        from app.services.query_engine import CatalogQueryEngine

        engine = CatalogQueryEngine.get_instance()
        catalog = engine.get_cursor().execute("SELECT * FROM planets").df()
        report = check_model_matches_catalog(
            self.ltr_model, Path(self.model_path), engine.active_version, Path(engine.artifacts_dir), catalog
        )
        if not report.ok:
            error = ExplanationsUnavailable(report)
            type(self)._unavailable, type(self)._unavailable_artifact = error, self.artifact
            logger.error("Explanations disabled: %s (details: %s)", error, report.as_dict())
            raise error
        self.consistency = report
        logger.info(
            "Explanation model verified against artifact %s: SHA-256 %s..., %d planets, max difference %.2g points",
            report.served_version,
            report.model_sha256[:12],
            report.planets_compared,
            report.max_score_difference,
        )

    @staticmethod
    def _served_artifact() -> ActiveArtifact:
        """The version the engine serves: one resolved version, never the pointer read again.

        The explainer loads lazily; asking the pointer here could name a version promoted after startup.
        """
        from app.services.query_engine import CatalogQueryEngine

        return CatalogQueryEngine.get_instance().artifact

    def explain_planet(self, planet_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute SHAP feature attributions and waterfall breakdown for a single planet.

        Args:
            planet_data: Dictionary of planet attributes

        Returns:
            Structured explanation dictionary with waterfall items, positive drivers, and barriers.
        """
        if hasattr(planet_data, "to_dict"):
            planet_dict = planet_data.to_dict()
        elif isinstance(planet_data, dict):
            planet_dict = planet_data
        else:
            planet_dict = dict(planet_data)

        # The same feature path as the served scores (RankerFeatureExtractor.transform), so the explanation
        # explains exactly the model input and prediction behind the catalog's score.
        X, raw_features = self._features(planet_dict)

        if getattr(self.ltr_model, "model_type", "lightgbm") == "logistic":
            # Exact Linear SHAP: phi_i = w_i * (x_i - mean_i)
            shap_values, base_value_raw, predicted_margin = self.ltr_model.get_linear_shap(X[0])
        else:
            # Native LightGBM TreeSHAP: shape (1, n_features + 1)
            contribs = self.ltr_model.model.booster_.predict(X, pred_contrib=True)[0]
            shap_values = contribs[:-1]
            base_value_raw = float(contribs[-1])
            predicted_margin = float(np.sum(shap_values) + base_value_raw)

        # Calibrated 0-100 scores derived directly from logit margin
        raw_prob = 1.0 / (1.0 + np.exp(-predicted_margin))
        calibrated_score = round(float(np.clip(raw_prob * 100.0, 0.0, 100.0)), 1)
        base_prob = 1.0 / (1.0 + np.exp(-base_value_raw))
        base_score = round(float(np.clip(base_prob * 100.0, 0.0, 100.0)), 1)

        # Raw features map prepared during extraction
        scale_factor = (calibrated_score - base_score) / (
            np.sum(shap_values) if abs(np.sum(shap_values)) > 1e-6 else 1.0
        )

        waterfall_items: List[Dict[str, Any]] = []
        for i, feat in enumerate(self.feature_names):
            phi = float(shap_values[i])
            meta = FEATURE_METADATA.get(feat, {"display_name": feat.replace("_", " ").title(), "description": ""})
            raw_val = raw_features.get(feat)

            # Impact in calibrated score units
            score_impact = round(phi * scale_factor, 1)

            if phi >= 0:
                direction = "positive"
                phi_rounded = round(phi, 4)
                if phi_rounded <= 0:
                    phi_rounded = 0.0001
            else:
                direction = "negative"
                phi_rounded = round(phi, 4)
                if phi_rounded >= 0:
                    phi_rounded = -0.0001

            waterfall_items.append(
                {
                    "feature": feat,
                    "display_name": meta["display_name"],
                    "description": meta.get("description", ""),
                    "raw_value": self._format_raw_value(feat, raw_val),
                    "shap_value": phi_rounded,
                    "score_impact": score_impact,
                    "direction": direction,
                    "abs_importance": abs(phi),
                }
            )

        # Sort by absolute SHAP impact
        waterfall_items.sort(key=lambda x: float(x["abs_importance"]), reverse=True)

        positive_drivers = [
            item for item in waterfall_items if item["direction"] == "positive" and float(item["shap_value"]) > 0
        ][:5]
        negative_barriers = [
            item for item in waterfall_items if item["direction"] == "negative" and float(item["shap_value"]) < 0
        ][:5]

        # Generate top 3 plain-English reasons for target prioritization
        reasons = [
            format_plain_english_reason(str(d["feature"]), str(d["display_name"]), str(d["raw_value"]))
            for d in positive_drivers[:3]
        ]

        # The catalog serves an out-of-fold score for planets labelled as JWST targets; the explanation can only
        # explain the production model, so it says whether the two scores are the same.
        served = pd.to_numeric(pd.Series([planet_dict.get("priority_score")]), errors="coerce").iloc[0]
        served_score = None if pd.isna(served) else float(served)
        exact_score = 100.0 / (1.0 + np.exp(-predicted_margin))

        return {
            "planet_name": planet_data.get("planet_name", "Target"),
            "ml_priority_score": calibrated_score,
            "served_priority_score": None if served_score is None else round(served_score, 2),
            "explains_served_score": None if served_score is None else bool(abs(exact_score - served_score) < 0.01),
            "base_score": base_score,
            "score_delta_from_base": round(calibrated_score - base_score, 1),
            "citation": "Lundberg & Lee (2017, NeurIPS)",
            "base_logit": round(base_value_raw, 4),
            "final_logit": round(predicted_margin, 4),
            "converted_percentile": calibrated_score,
            "mathematical_invariants": {
                "base_margin": round(base_value_raw, 6),
                "sum_shap_margin": round(float(np.sum(shap_values)), 6),
                "predicted_margin": round(predicted_margin, 6),
                "reconstruction_error": float(abs(np.sum(shap_values) + base_value_raw - predicted_margin)),
            },
            "top_positive_drivers": positive_drivers,
            "top_negative_barriers": negative_barriers,
            "reasons": reasons,
            "full_waterfall": waterfall_items,
        }
