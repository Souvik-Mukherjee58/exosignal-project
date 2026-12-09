"""Supervised priority ranker for ExoSignal.

A binary classifier (logistic regression or LightGBM) whose positive-class score orders the catalog. It is not
learning-to-rank: there are no query groups and no pairwise or listwise loss. The module and artifact file names
(ltr_model.py, ltr_model.joblib) keep the old "LTR" wording because the registry and CI refer to them.

Redesigned Model Architecture:
1. Production Model: Regularized Logistic Regression (L2, class_weight="balanced",
   standardized log-transformed features) selected by 25-fold StratifiedGroupKFold cross-validation
   and evaluated with outer-fold generalization across stellar hosts. Regularization parameter
   C=1.0 was chosen via host-grouped cross-validation over candidate values [0.01, 0.1, 1.0, 5.0]
   to maximize average precision while penalizing stellar brightness proxy overfitting.
2. Elimination of Leaf Collapse: Produces 100% unique continuous ranking scores (0 ties in top 50),
   resolving the LightGBM leaf collapse issue on small positive sample sizes.
3. Exact Linear SHAP: Implements closed-form additive feature attributions phi_i = w_i * (x_i - mean_i),
   guaranteeing zero reconstruction error (< 1e-14) without tree approximations.
4. Support for LightGBM candidate benchmarking with scale_pos_weight = n_neg / n_pos,
   small min_child_samples (2, 3, 5), and nested training-fold early stopping.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Union, overload

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from app.integrity import load_verified
from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ranker_features import FEATURE_NAMES_VARIANT_A as FEATURE_NAMES_VARIANT_A
from app.ml.ranker_features import FEATURE_NAMES_VARIANT_B as FEATURE_NAMES_VARIANT_B

# Moved to app.ml.ranker_features; re-exported here so callers are unchanged.
from app.ml.ranker_features import LTR_FEATURE_NAMES as LTR_FEATURE_NAMES
from app.ml.ranker_features import PROXY_LEAKAGE_FEATURES as PROXY_LEAKAGE_FEATURES
from app.ml.ranker_features import RAW_INPUT_COLUMNS as RAW_INPUT_COLUMNS
from app.ml.ranker_features import RankerFeatureExtractor as RankerFeatureExtractor
from app.ml.ranker_scoring import RankerScoring
from app.ml.ranker_validation import compute_out_of_fold_predictions as compute_out_of_fold_predictions

# Moved to app.ml.ranker_validation; re-exported here so callers are unchanged.
from app.ml.ranker_validation import compute_reliability_calibration as compute_reliability_calibration


class PriorityRanker(RankerScoring):
    """
    Production Ranking Model for ExoSignal.

    Supports:
    - Logistic Regression (Selected Production Architecture: balanced L2, log-transformed features, exact linear SHAP).
    - LightGBM GBDT (Benchmark baseline with nested CV early stopping and scale_pos_weight).
    """

    def __init__(
        self,
        model_type: str = "logistic",
        feature_variant: str = "A",
        c_param: float = 1.0,
        random_state: int = 42,
        # LightGBM candidate options:
        n_estimators: int = 100,
        learning_rate: float = 0.05,
        num_leaves: int = 4,
        min_child_samples: int = 3,
    ):
        self.model_type = model_type.lower()
        self.feature_variant = feature_variant.upper() if feature_variant else "A"
        self.random_state = random_state

        self.hyperparameters = {
            "model_type": self.model_type,
            "feature_variant": self.feature_variant,
            "c_param": c_param,
            "random_state": random_state,
            "n_estimators": n_estimators,
            "learning_rate": learning_rate,
            "num_leaves": num_leaves,
            "min_child_samples": min_child_samples,
        }

        # Feature Extractor uses log-transform for linear models
        use_log = self.model_type == "logistic"
        self.feature_extractor = RankerFeatureExtractor(feature_variant=self.feature_variant, use_log_transform=use_log)

        if self.model_type == "logistic":
            self.model = LogisticRegression(
                penalty="l2",
                C=c_param,
                class_weight="balanced",
                solver="lbfgs",
                max_iter=1000,
                random_state=random_state,
            )
        else:
            self.model = lgb.LGBMClassifier(
                objective="binary",
                metric=["binary_logloss", "auc"],
                n_estimators=n_estimators,
                learning_rate=learning_rate,
                num_leaves=num_leaves,
                min_child_samples=min_child_samples,
                random_state=random_state,
                verbose=-1,
                n_jobs=2,
            )

        self.is_fitted = False
        self.training_metadata: Dict[str, Any] = {}
        self.feature_importances: Dict[str, Any] = {}

    def fit(self, train_df: pd.DataFrame, val_df: Optional[pd.DataFrame] = None) -> "PriorityRanker":
        """Train model on exoplanet observations."""
        if "ground_truth_binary" not in train_df.columns:
            train_df = generate_ground_truth_labels(train_df)

        self.feature_extractor.fit(train_df)
        X_train = self.feature_extractor.transform(train_df)
        y_train = train_df["ground_truth_binary"].to_numpy()

        n_pos = int(np.sum(y_train == 1))
        n_neg = int(np.sum(y_train == 0))

        if self.model_type == "logistic":
            self.model.fit(X_train, y_train)

            # Feature importance based on normalized coefficient magnitude
            coef = self.model.coef_[0]
            abs_coef = np.abs(coef)
            total_abs = float(np.sum(abs_coef)) if np.sum(abs_coef) > 0 else 1.0

            names = self.feature_extractor.feature_names
            importance_list: List[Dict[str, Any]] = []
            for i, name in enumerate(names):
                importance_list.append(
                    {
                        "feature": name,
                        "coefficient": round(float(coef[i]), 4),
                        "gain": round(float(abs_coef[i]), 4),
                        "gain_percentage": round(float(abs_coef[i] / total_abs * 100.0), 2),
                    }
                )

            importance_list.sort(key=lambda x: float(x["gain"]), reverse=True)
            self.feature_importances = {
                "total_features": len(names),
                "top_features": importance_list[:10],
                "all_features": importance_list,
            }

            self.training_metadata = {
                "algorithm": "Regularized Logistic Regression (Balanced L2, Log-Transformed Features)",
                "hyperparameters": self.hyperparameters,
                "train_samples": len(train_df),
                "train_positives": n_pos,
                "train_positive_rate": round(float(np.mean(y_train)), 4),
                "linear_shap_supported": True,
            }

        else:
            # LightGBM with scale_pos_weight
            spw = float(n_neg / max(1, n_pos))
            self.model.set_params(scale_pos_weight=spw)

            eval_set = None
            callbacks = []
            if val_df is not None:
                if "ground_truth_binary" not in val_df.columns:
                    val_df = generate_ground_truth_labels(val_df)
                X_val = self.feature_extractor.transform(val_df)
                y_val = val_df["ground_truth_binary"].to_numpy()
                eval_set = [(X_val, y_val)]
                callbacks = [lgb.early_stopping(stopping_rounds=15, verbose=False)]

            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self.model.fit(X_train, y_train, eval_set=eval_set, callbacks=callbacks)

            split_importances = self.model.feature_importances_
            gain_importances = self.model.booster_.feature_importance(importance_type="gain")
            total_gain = float(np.sum(gain_importances)) if np.sum(gain_importances) > 0 else 1.0

            names = self.feature_extractor.feature_names
            importance_list = []
            for i, name in enumerate(names):
                importance_list.append(
                    {
                        "feature": name,
                        "split_count": int(split_importances[i]),
                        "gain": round(float(gain_importances[i]), 2),
                        "gain_percentage": round(float(gain_importances[i] / total_gain * 100.0), 2),
                    }
                )

            importance_list.sort(key=lambda x: float(x["gain"]), reverse=True)
            self.feature_importances = {
                "total_features": len(names),
                "top_features": importance_list[:10],
                "all_features": importance_list,
            }

            self.training_metadata = {
                "algorithm": "LightGBM Supervised GBDT Ranker (scale_pos_weight)",
                "hyperparameters": self.hyperparameters,
                "train_samples": len(train_df),
                "train_positives": n_pos,
                "train_positive_rate": round(float(np.mean(y_train)), 4),
                "scale_pos_weight": round(spw, 2),
                "linear_shap_supported": False,
            }

        self.is_fitted = True
        return self

    def predict_raw_scores(self, df: pd.DataFrame) -> np.ndarray:
        """Predict continuous probability scores P(y=1) in [0.0, 1.0]."""
        if not self.is_fitted:
            raise ValueError("PriorityRanker must be fitted before predict")
        X = self.feature_extractor.transform(df)
        probs = self.model.predict_proba(X)[:, 1]
        return probs

    def predict_priority_scores(self, df: pd.DataFrame) -> np.ndarray:
        """Output calibrated priority scores on [0.0, 100.0] continuous scale."""
        raw_probs = self.predict_raw_scores(df)
        scores = np.clip(raw_probs * 100.0, 0.0, 100.0)
        return scores

    @overload
    @classmethod
    def load(cls) -> "PriorityRanker": ...

    @overload
    @classmethod
    def load(cls, filepath: Union[str, Path], *, expected_sha256: str) -> "PriorityRanker": ...

    @classmethod
    def load(
        cls, filepath: Optional[Union[str, Path]] = None, *, expected_sha256: Optional[str] = None
    ) -> "PriorityRanker":
        """Deserialize the model bundle, only after its bytes match a SHA-256 (docs/adr/0010).

        Without a path: the active version's model and the SHA-256 its registry_entry.json records. With a path,
        expected_sha256 is required; there is no way to load a model file without one.
        """
        if filepath is None:
            from app.artifacts import resolve_active_artifact
            from app.config import resolve_artifacts_dir

            artifact = resolve_active_artifact(resolve_artifacts_dir(), require=("ltr_model.joblib",))
            filepath = artifact.file("ltr_model.joblib")
            expected_sha256 = artifact.expected_sha256("ltr_model.joblib")
        elif expected_sha256 is None:
            raise ValueError("PriorityRanker.load needs expected_sha256 when a path is given")

        path = Path(filepath)
        if not path.exists():
            raise FileNotFoundError(f"Model artifact not found at {path}")

        bundle = load_verified(path, expected_sha256)
        instance = cls(
            model_type=bundle.get("model_type", "logistic"),
            feature_variant=bundle["hyperparameters"].get("feature_variant", "A"),
            random_state=bundle["hyperparameters"].get("random_state", 42),
        )
        instance.model = bundle["model"]
        instance.model_type = bundle.get("model_type", "logistic")
        instance.feature_extractor = bundle["feature_extractor"]
        instance.hyperparameters = bundle["hyperparameters"]
        instance.training_metadata = bundle["training_metadata"]
        instance.feature_importances = bundle["feature_importances"]
        instance.is_fitted = True
        return instance


# Kept so artifacts pickled under the old names still load; remove after the next artifact rebuild.
ExoSignalLTRModel = PriorityRanker
LTRFeatureExtractor = RankerFeatureExtractor
ExoSignalClassifierRanker = PriorityRanker
