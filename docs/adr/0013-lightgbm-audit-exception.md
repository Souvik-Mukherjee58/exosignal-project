# ADR 0013: Time-limited pip-audit exception for GHSA-fhjh-xqqj-cjf5 (LightGBM 4.7.0)

- **Status**: Accepted by the project owner on 2026-12-24
- **Date**: 2026-12-24
- **Decider**: the project owner
- **Expires**: 2027-01-22. From that date the guard test `backend/tests/test_ci_audit_steps.py` fails, and CI is
  red again until this exception is removed or a new decision extends it.

## Context

CI audits the hashed Python locks with `pip-audit` and fails on any known vulnerability (CONTRIBUTING.md,
"Dependency audits"). Since 2026-12-21 every run fails on one advisory:

- **Advisory**: GHSA-fhjh-xqqj-cjf5, alias CVE-2026-92786 (CWE-787, out-of-bounds write). GitHub-reviewed, severity
  high; CVSS 3.1 `AV:L/AC:L/PR:N/UI:R/S:U/C:H/I:H/A:H`.
- **Affected component**: `lightgbm==4.7.0`, pinned in `backend/requirements.txt`, `backend/requirements-dev.txt`
  and `backend/requirements-dev-win.txt`. Every LightGBM release up to and including 4.7.0 is affected.
- **Flaw**: when LightGBM parses a _text model_, it does not validate the child and split-feature indices. A crafted
  model file can then write out of bounds in `leaf_depth_` during SHAP prediction (`pred_contrib=True`).
- **Fix status**: none released. 4.7.0 is the newest version on PyPI. Upstream issue
  [lightgbm-org/LightGBM#7357](https://github.com/lightgbm-org/LightGBM/issues/7357) is open, and the fix,
  [PR #7366](https://github.com/lightgbm-org/LightGBM/pull/7366), is unmerged.

The policy's only path, upgrading to the first fixed version, does not exist. Installing the unreleased fix from a
branch would put an unreviewed build into the hashed locks.

## Exposure assessment

To exploit the flaw, someone has to make the application load a LightGBM model they crafted and then compute SHAP
contributions with it.

- **The served model is not LightGBM.** The active version's selected model is the logistic ranker
  (`manifest.json`, `models.production_hyperparameters.model_type: logistic`). The explainer calls `pred_contrib=True`
  (`app/ml/explainability.py`) only for a LightGBM model, so the API does not reach the vulnerable path today.
- **No text model is ever parsed from input.** No code calls `lgb.Booster(model_file=...)`,
  `model_from_string`, or accepts a model upload. LightGBM models exist only inside the joblib pickles that
  ExoSignal writes itself.
- **Models are loaded only after hash verification** (ADR 0010). `app/integrity.load_verified` unpickles only bytes
  whose SHA-256 equals the hash recorded in the version's registry entry. A swapped model is refused before it is
  read.
- **Where LightGBM still runs**: training and benchmarking the candidate models (`app/ml/ltr_model.py`, the
  evaluation baselines, `scripts/generate_nested_cv.py`) on models the same process has just trained.

Residual risk: someone who can already replace an artifact _and_ its recorded hash, and promote a LightGBM model,
could reach the flaw. That attacker can already run arbitrary code through the pickle, so this advisory adds no new
capability.

## Decision

1. CI's pip-audit step adds exactly `--ignore-vuln GHSA-fhjh-xqqj-cjf5`. It ignores this one advisory (pip-audit also
   matches its CVE alias) and nothing else. Any other LightGBM advisory, or any advisory in another package, still
   fails CI. The lock files are unchanged, so model training and benchmarking work as before.
2. `backend/tests/test_ci_audit_steps.py` holds the only allowed exception, with its expiry date. It fails if the
   workflow ignores any other advisory, if the step does not match the allowed command exactly, if this ADR is
   missing, or on or after 2027-01-22. The other bans stay: `--omit`, a lower npm audit level, and
   `continue-on-error`.

## Compensating controls

- SHA-256 verification of every pickle before it is loaded (ADR 0010), and fail-closed artifact resolution
  (ADR 0009).
- The served model is logistic. Promoting a LightGBM model is a deliberate registry change (ADR 0012), and a reviewer
  should read this ADR before approving one while the exception is active.
- The exception expires automatically. It cannot become a permanent ignore list without a new decision.

## Removal

When LightGBM publishes a release that fixes GHSA-fhjh-xqqj-cjf5:

1. Bump `lightgbm` in `backend/requirements.in` and regenerate the three locks with the lock workflow
   (CONTRIBUTING.md).
2. Remove `--ignore-vuln GHSA-fhjh-xqqj-cjf5` from `.github/workflows/ci.yml`.
3. Empty `AUDIT_EXCEPTIONS` in `backend/tests/test_ci_audit_steps.py`.
4. Mark this ADR **Superseded**, naming the fixed version.

If no fix exists by 2027-01-22, the test fails, and the owner either removes the exception (CI stays red, as the
policy says) or records a new, dated decision.
