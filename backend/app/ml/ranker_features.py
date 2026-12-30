"""The ranker's features: names, variants, raw inputs and RankerFeatureExtractor (moved from app.ml.ltr_model).

Artifacts pickled the extractor as app.ml.ltr_model.RankerFeatureExtractor; ltr_model re-exports it, so they load."""

from typing import Any, Dict, List, Mapping, Optional, Tuple, cast

import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler

from app.ml.transmission_metrics import estimate_planet_mass

# Core physical and derived interaction features used by the ranker
LTR_FEATURE_NAMES: List[str] = [
    # Primary physical dimensions
    "planet_radius",
    "planet_mass",
    "orbital_period",
    "semi_major_axis",
    "equilibrium_temperature",
    "stellar_effective_temperature",
    "stellar_radius",
    "stellar_mass",
    "stellar_metallicity",
    "distance",
    "j_magnitude",
    "k_magnitude",
    "earth_similarity",
    # Derived astrophysical interaction features
    "transit_depth_proxy",  # (R_p / R_*)^2
    "scale_height_proxy",  # T_eq * R_p^2 / M_p
    "transmission_snr_proxy",  # (R_p * H) / (R_*^2) * 10^(-m_J / 5)
    "bulk_density_proxy",  # M_p / R_p^3
    "insolation_flux",  # L_* / a^2
    "distance_attenuation",  # 1 / (1 + d / 100)
    "infrared_brightness_proxy",  # 10^(-m_K / 5)
    "hz_proximity_score",  # Continuous Habitable Zone score
]

# Analytical proxy features removed in Variant B to eliminate mathematical leakage
PROXY_LEAKAGE_FEATURES: List[str] = ["transmission_snr_proxy", "scale_height_proxy", "transit_depth_proxy"]

FEATURE_NAMES_VARIANT_A: List[str] = LTR_FEATURE_NAMES
FEATURE_NAMES_VARIANT_B: List[str] = [f for f in LTR_FEATURE_NAMES if f not in PROXY_LEAKAGE_FEATURES]

# Every catalog column RankerFeatureExtractor._extract_raw_features reads: its output depends on these and nothing else
# (tests/test_explanation_consistency.py checks it), so they identify a planet's features, e.g. for a cache.
RAW_INPUT_COLUMNS: Tuple[str, ...] = (
    "planet_radius",
    "planet_mass",
    "orbital_period",
    "semi_major_axis",
    "equilibrium_temperature",
    "stellar_effective_temperature",
    "stellar_radius",
    "stellar_mass",
    "stellar_metallicity",
    "distance",
    "j_magnitude",
    "k_magnitude",
    "earth_similarity",
    "hz_status",
)


class RankerFeatureExtractor:
    """Extracts, log-transforms, and standardizes physical and interaction features for ranking."""

    def __init__(self, feature_variant: str = "A", use_log_transform: bool = True):
        self.feature_variant = feature_variant.upper() if feature_variant else "A"
        if self.feature_variant in ("B", "NO_PROXIES"):
            self.feature_names = FEATURE_NAMES_VARIANT_B
        else:
            self.feature_names = FEATURE_NAMES_VARIANT_A

        self.use_log_transform = use_log_transform
        self.scaler = StandardScaler()
        self.median_impute_values: Dict[str, float] = {}
        self.background_mean: Optional[np.ndarray] = None
        self.is_fitted = False

    def _extract_raw_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """Derive physical interaction terms and handle missing values."""
        df = df.copy()

        # 1. Planet Mass with Chen & Kipping fallback
        r_p = pd.to_numeric(df.get("planet_radius", pd.Series(np.nan, index=df.index)), errors="coerce")
        m_p = pd.to_numeric(df.get("planet_mass", pd.Series(np.nan, index=df.index)), errors="coerce")

        missing_mass = m_p.isna() | (m_p <= 0)
        estimated_masses = r_p[missing_mass].apply(estimate_planet_mass)
        m_p = m_p.copy()
        m_p[missing_mass] = estimated_masses

        # Core parameters
        p_orb = pd.to_numeric(df.get("orbital_period", pd.Series(np.nan, index=df.index)), errors="coerce")
        sma = pd.to_numeric(df.get("semi_major_axis", pd.Series(np.nan, index=df.index)), errors="coerce")
        teq = pd.to_numeric(df.get("equilibrium_temperature", pd.Series(np.nan, index=df.index)), errors="coerce")
        t_star = pd.to_numeric(
            df.get("stellar_effective_temperature", pd.Series(np.nan, index=df.index)), errors="coerce"
        )
        r_star = pd.to_numeric(df.get("stellar_radius", pd.Series(np.nan, index=df.index)), errors="coerce")
        m_star = pd.to_numeric(df.get("stellar_mass", pd.Series(np.nan, index=df.index)), errors="coerce")
        fe_h = pd.to_numeric(df.get("stellar_metallicity", pd.Series(np.nan, index=df.index)), errors="coerce")
        dist = pd.to_numeric(df.get("distance", pd.Series(np.nan, index=df.index)), errors="coerce")
        jmag = pd.to_numeric(df.get("j_magnitude", pd.Series(np.nan, index=df.index)), errors="coerce")
        kmag = pd.to_numeric(df.get("k_magnitude", pd.Series(np.nan, index=df.index)), errors="coerce")
        esi = pd.to_numeric(df.get("earth_similarity", pd.Series(np.nan, index=df.index)), errors="coerce")

        # Fallback magnitude resolution
        jmag = jmag.fillna(kmag + 0.8)
        kmag = kmag.fillna(jmag - 0.8)

        # 2. Derived interaction features
        rp_rs_ratio = (r_p * 0.009168) / np.maximum(0.01, r_star)
        transit_depth_proxy = np.clip(rp_rs_ratio**2, 0.0, 0.1)

        safe_mass = np.maximum(0.01, m_p)
        safe_radius = np.maximum(0.01, r_p)
        bulk_density_proxy = np.clip(safe_mass / (safe_radius**3), 0.01, 100.0)

        # Atmospheric scale height H propto T_eq * R_p^2 / M_p
        scale_height_proxy = np.clip((teq * (safe_radius**2)) / safe_mass, 0.0, 50000.0)

        # Transmission SNR proxy ~ (R_p * H) / R_*^2 * 10^(-m_J / 5)
        trans_geom = (r_p * scale_height_proxy) / (np.maximum(0.01, r_star) ** 2)
        flux_factor_j = 10.0 ** (-np.clip(jmag.fillna(14.0), 0.0, 25.0) / 5.0)
        transmission_snr_proxy = np.clip(trans_geom * flux_factor_j * 0.001, 0.0, 1000.0)

        # Insolation flux L / a^2
        stellar_lum = (np.maximum(0.01, r_star) ** 2) * ((np.maximum(1000.0, t_star) / 5780.0) ** 4)
        insolation_flux = np.clip(stellar_lum / (np.maximum(0.001, sma) ** 2), 0.001, 10000.0)

        # Distance attenuation
        distance_attenuation = np.where(dist.notna() & (dist >= 0), 1.0 / (1.0 + dist / 100.0), 0.1)

        # Infrared brightness proxy
        infrared_brightness_proxy = 10.0 ** (-np.clip(kmag.fillna(14.0), 0.0, 25.0) / 5.0)

        # Habitable zone proximity. Outside the range of the fit nothing is extrapolated: the value of a missing status.
        hz_mapping = {
            "Inside HZ": 1.0,
            "Near HZ": 0.65,
            "Outside HZ": 0.15,
            "Outside model range": 0.30,
            "Insufficient data": 0.30,
        }
        hz_status = df.get("hz_status", pd.Series("Insufficient data", index=df.index)).astype(str)
        hz_proximity_score = hz_status.map(hz_mapping).fillna(0.30)

        features_df = pd.DataFrame(
            {
                "planet_radius": r_p,
                "planet_mass": m_p,
                "orbital_period": p_orb,
                "semi_major_axis": sma,
                "equilibrium_temperature": teq,
                "stellar_effective_temperature": t_star,
                "stellar_radius": r_star,
                "stellar_mass": m_star,
                "stellar_metallicity": fe_h,
                "distance": dist,
                "j_magnitude": jmag,
                "k_magnitude": kmag,
                "earth_similarity": esi.fillna(0.3),
                "transit_depth_proxy": transit_depth_proxy,
                "scale_height_proxy": scale_height_proxy,
                "transmission_snr_proxy": transmission_snr_proxy,
                "bulk_density_proxy": bulk_density_proxy,
                "insolation_flux": insolation_flux,
                "distance_attenuation": distance_attenuation,
                "infrared_brightness_proxy": infrared_brightness_proxy,
                "hz_proximity_score": hz_proximity_score,
            },
            index=df.index,
        )

        return features_df

    def _apply_log_transform(self, df_feats: pd.DataFrame) -> pd.DataFrame:
        """Apply log1p transformation to positive-skewed astrophysical features."""
        df_out = df_feats.copy()
        for col in df_out.columns:
            if col not in ("stellar_metallicity", "hz_proximity_score"):
                df_out[col] = np.log1p(np.maximum(0.0, df_out[col]))
        return df_out

    def _scale(self, raw_feats: pd.DataFrame) -> np.ndarray:
        """Impute with the training medians, log-transform and standardize: the one path for training, scoring and SHAP."""
        imputed_feats = raw_feats.fillna(self.median_impute_values).fillna(0.0)
        if self.use_log_transform:
            imputed_feats = self._apply_log_transform(imputed_feats)
        return cast(np.ndarray, self.scaler.transform(imputed_feats))

    def fit(self, df: pd.DataFrame) -> "RankerFeatureExtractor":
        """Fit scaler and store median imputation and background baseline on training set."""
        raw_feats = self._extract_raw_features(df)[self.feature_names]
        self.median_impute_values = raw_feats.median().to_dict()

        imputed_feats = raw_feats.fillna(self.median_impute_values).fillna(0.0)
        if self.use_log_transform:
            imputed_feats = self._apply_log_transform(imputed_feats)

        self.scaler.fit(imputed_feats)
        X_scaled = self.scaler.transform(imputed_feats)
        self.background_mean = np.mean(X_scaled, axis=0)
        self.is_fitted = True
        return self

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        """Transform dataframe into scaled feature matrix."""
        return self.transform_with_raw(df)[0]

    def transform_with_raw(self, df: pd.DataFrame) -> Tuple[np.ndarray, pd.DataFrame]:
        """Scaled feature matrix and the raw features (before imputation; NaN where the archive has no value)."""
        if not self.is_fitted:
            raise ValueError("RankerFeatureExtractor must be fitted before transform")
        raw_feats = self._extract_raw_features(df)[self.feature_names]
        return self._scale(raw_feats), raw_feats

    def transform_single(self, record: Mapping[str, Any]) -> Tuple[np.ndarray, Dict[str, Any]]:
        """Scaled features (shape (1, n)) and raw features of one planet.

        Uses exactly the code of transform(), so an explanation explains the score that the catalog serves.
        Raw features are the values before imputation (NaN where the archive has no value).
        """
        X, raw_feats = self.transform_with_raw(pd.DataFrame([dict(record)]))
        return X, raw_feats.iloc[0].to_dict()
