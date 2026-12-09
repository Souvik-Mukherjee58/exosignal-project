"""Value formatting and the pairwise comparison of SHAPExplainer (moved from app.ml.explainability)."""

from typing import TYPE_CHECKING, Any, Dict, List

import pandas as pd

from app.ml.explanation_text import (  # moved to app.ml.explanation_text; re-exported here, callers unchanged
    FEATURE_METADATA as FEATURE_METADATA,
)
from app.ml.explanation_text import (
    PLAIN_ENGLISH_TEMPLATES as PLAIN_ENGLISH_TEMPLATES,
)
from app.ml.explanation_text import (
    format_plain_english_reason as format_plain_english_reason,
)


class ExplanationViews:
    """SHAPExplainer's value formatting and pairwise comparison, moved verbatim; SHAPExplainer inherits them."""

    if TYPE_CHECKING:  # provided by SHAPExplainer; declared for the type checker only
        feature_names: List[str]

        def explain_planet(self, planet_data: Dict[str, Any]) -> Dict[str, Any]: ...

    def _format_raw_value(self, feature: str, val: Any) -> str:
        """Format raw physical feature value with appropriate physical unit."""
        if val is None or pd.isna(val):
            return "N/A"
        try:
            num = float(val)
        except (ValueError, TypeError):
            return str(val)

        meta = FEATURE_METADATA.get(feature, {})
        unit = meta.get("unit", "")

        if "magnitude" in feature:
            return f"{num:.2f} mag"
        if "radius" in feature:
            return f"{num:.2f} {unit}"
        if "mass" in feature:
            return f"{num:.2f} {unit}"
        if "temperature" in feature or "teff" in feature:
            return f"{num:.0f} K"
        if "period" in feature:
            return f"{num:.2f} d"
        if "distance" in feature and "attenuation" not in feature:
            return f"{num:.1f} pc"
        if "semi_major" in feature:
            return f"{num:.3f} AU"
        if "proxy" in feature or "factor" in feature:
            return f"{num:.3f}"
        return f"{num:.2f} {unit}".strip()

    def explain_comparison(self, planet_a_data: Dict[str, Any], planet_b_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Explain the ranking delta between two planets using differential SHAP attributions:
        Delta_phi_i = phi_i(A) - phi_i(B).

        Identifies the exact physical drivers explaining why Planet A is ranked higher than Planet B.
        """
        expl_a = self.explain_planet(planet_a_data)
        expl_b = self.explain_planet(planet_b_data)

        shap_a = {item["feature"]: item for item in expl_a["full_waterfall"]}
        shap_b = {item["feature"]: item for item in expl_b["full_waterfall"]}

        diff_items = []
        for feat in self.feature_names:
            item_a = shap_a[feat]
            item_b = shap_b[feat]
            diff_shap = round(item_a["shap_value"] - item_b["shap_value"], 4)
            diff_score = round(item_a["score_impact"] - item_b["score_impact"], 1)

            diff_items.append(
                {
                    "feature": feat,
                    "display_name": item_a["display_name"],
                    "planet_a_value": item_a["raw_value"],
                    "planet_b_value": item_b["raw_value"],
                    "diff_shap": diff_shap,
                    "diff_score_impact": diff_score,
                    "advantage": "Planet A" if diff_shap > 0 else "Planet B",
                    "abs_diff": abs(diff_shap),
                }
            )

        diff_items.sort(key=lambda x: x["abs_diff"], reverse=True)

        return {
            "planet_a": expl_a["planet_name"],
            "planet_b": expl_b["planet_name"],
            "planet_a_score": expl_a["ml_priority_score"],
            "planet_b_score": expl_b["ml_priority_score"],
            "score_advantage": round(expl_a["ml_priority_score"] - expl_b["ml_priority_score"], 1),
            "primary_drivers_for_advantage": [item for item in diff_items if item["advantage"] == "Planet A"][:5],
            "primary_drivers_for_disadvantage": [item for item in diff_items if item["advantage"] == "Planet B"][:5],
            "differential_waterfall": diff_items,
        }
