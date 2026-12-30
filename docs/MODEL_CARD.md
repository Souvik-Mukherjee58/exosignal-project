# ExoSignal Model Card: Spectroscopic Follow-Up Prioritization Ranker

Following the standardized model reporting framework (_Mitchell et al., FAT_ 2019\*).

---

## 1. Model Details

- **Model Identifier**: ExoSignal Production Ranker (Variant A)
- **Model Version**: `v1_2026-10-29`
- **Model Type**: Regularized Logistic Regression with Balanced Class Weighting ($L_2$, $C=1.0$) over standardized, log-transformed astrophysical features.
- **Explainability Engine**: Exact Linear SHAP attribution via native analytic formulation, with $\sum_{i=1}^{21} \phi_i + \text{Base} = \text{logit}$ to floating-point precision. The score is $100\,\sigma(\text{logit})$: a ranking score, not a calibrated probability.
- **Maintainer**: Souvik Mukherjee (`Souvik-Mukherjee58`)
- **License**: MIT (see `LICENSE`)

---

## 2. Intended Use

### Primary Intended Use

- Assisting astronomical researchers, observing teams, and Telescope Allocation Committees (TAC) in prioritizing known transiting exoplanets for atmospheric characterization via **transmission spectroscopy** with the James Webb Space Telescope (JWST) and future observatories (e.g., Ariel, HWO).
- Providing interpretable, physically motivated ranking scores and local feature attributions (Linear SHAP waterfalls) explaining why individual targets rank higher or lower.

### Target Users

- Exoplanet astronomers, observational astrophysicists, and instrument science teams.

---

## 3. Out-of-Scope & Prohibited Use Cases

> [!CAUTION] > **Scientific & Astrobiological Disclaimer**
> ExoSignal scores represent **comparative observational utility for transmission spectroscopy** based on transit geometry, host star infrared brightness, and atmospheric scale height.
>
> - **NOT an Extraterrestrial Life Detector**: High scores do **not** indicate evidence or probability of extraterrestrial life, biosignatures, or technological intelligence.
> - **NOT a Habitability Index**: While habitability status is tracked as an auxiliary physical parameter, hot gas giants (e.g., WASP-121 b, HD 209458 b) often achieve the highest observational SNR while being completely uninhabitable.
> - **NOT for Non-Transiting Targets**: Non-transiting planets discovered via radial velocity or direct imaging cannot undergo transmission spectroscopy. They have no rank, and the API serves no score for them (the artifact file does store meaningless model outputs for them).

---

## 4. Training Data & Preprocessing

- **Data Source**: NASA Exoplanet Archive (`pscomppars`, composite parameters).
- **Ground Truth Reference**: 32 **unverified** candidate JWST transmission targets across 24 host stars (prevalence 0.69%) in the current artifact; human review against STScI/MAST is pending (see `reports/LABEL_REVIEW.md`).
- **Eligibility Filter**: Restricted strictly to transiting planets with valid stellar and planetary measurements ($N = 4,643$ eligible out of 6,451 raw catalog entries).
- **Feature Space (21 Features)**:
  - _Planetary parameters_: $R_p$ (planet radius), $M_p$ (planet mass, with an empirical fallback that is **not** Chen & Kipping 2017 above 1.23 $R_\oplus$; see README), $P$ (orbital period), $a$ (semi-major axis), $T_{eq}$ (equilibrium temperature).
  - _Stellar parameters_: $T_{eff}$ (effective temperature), $R_*$ (stellar radius), $M_*$ (stellar mass), $[Fe/H]$ (metallicity), $d$ (distance), $J$ and $K$ band infrared magnitudes.
  - _Astrophysical proxies_: Geometric transit depth proxy $(R_p/R_*)^2$, atmospheric scale height proxy $(T_{eq}/g)$, bulk density, insolation flux, infrared brightness, distance attenuation, and transmission SNR proxy.
- **Transformation**: Robust log-transformations on power-law physical quantities ($\log(d)$, $\log(R_p)$, $\log(T_{eq})$), median imputation on secondary missing values, and standard scaling.

---

## 5. Quantitative Evaluation & Metrics

All values are **provisional**: they use unverified labels. Evaluated across **25 host-grouped folds** (`StratifiedGroupKFold`, 5 seeds $\times$ 5 folds) grouped by host star (`hostname`):

| Evaluation Metric                   | Baseline (TSM-Only) | ExoSignal Production Model |   Improvement    |  95% Bootstrap CI  |
| :---------------------------------- | :-----------------: | :------------------------: | :--------------: | :----------------: |
| **Average Precision (AP / PR-AUC)** |       0.2247        |         **0.4597**         |   **+0.2350**    | [+0.1443, +0.3275] |
| **NDCG@25**                         |       0.3902        |         **0.6017**         |   **+0.2115**    | [+0.1117, +0.3125] |
| **Precision@10**                    |       0.2240        |         **0.3200**         |   **+0.0960**    | [+0.0160, +0.1840] |
| **Recall@50**                       |       0.5479        |         **0.7459**         |   **+0.1980**    | [+0.0940, +0.3020] |
| **LOHO Median Rank**                |        341.0        |    **41.5** (Top 0.89%)    | **-299.5 ranks** |         —          |

---

## 6. Known Biases & Limitations

1. **Severe Target Imbalance ($n_{pos} = 32$, unverified)**: the current artifact uses 32 candidate labels ($0.69\%$ prevalence). Live MAST data (2026-11-22) shows JWST transits of over 100 planets, so the label set is incomplete as well as unverified.
2. **Human Committee Selection Bias**: Positive ground truth labels reflect human Telescope Allocation Committee (TAC) proposal approvals rather than raw atmospheric signal ground truth.
3. **Observational Malmquist Bias**: Targets are heavily skewed toward nearby ($d < 100\text{ pc}$), infrared-bright host stars ($K < 10$) with large transit depths.
4. **Unlabeled Candidates $\neq$ Negative Targets**: Planets not yet approved for JWST time may possess exceptional spectroscopic utility that has not yet been proposed.

---

5. **Habitable Zone Range and Mass**: The Kopparapu et al. (2014) polynomials hold for host stars of 2600–7200 K and are used for 1 Earth mass whatever the planet's mass. 80 catalog planets orbit stars outside that range. The code gives them a status only if it is the same at the star's temperature and at the nearest end of the range, and marks it `hz_extrapolated`; this shows that extrapolating does not matter, not that the status is correct. Otherwise the status is `Outside model range`, scored like `Outside HZ`. Artifact `v1_2026-10-29` was built before this rule and extrapolates without saying so ([design](design/hz-kopparapu-2014.md)).
6. **Earth Similarity Index**: Uses equilibrium instead of surface temperature and normalises the weights to sum to 1, unlike the published $w_i/n$ exponents.
7. **Missing Values**: Median imputation (ranking and anomaly models) and neutral defaults (heuristic score) are modelling assumptions, not measurements.
8. **Anomaly Scores**: Exploratory statistical outlier scores. They are not evidence of extraterrestrial activity.

---

## 7. Model Maintenance & Artifact Regeneration

To regenerate the end-to-end data pipeline, feature engineering, model training, evaluation metrics, and Parquet artifacts:

```bash
cd backend && python -m app.pipeline build
```

This ingests composite archival data, computes physical proxies, requires at least 15 human-verified labels (there are none yet, so the build stops), performs grouped cross-validation, exports model weights (ltr_model.joblib), and saves the Parquet dataset (planets.parquet).
