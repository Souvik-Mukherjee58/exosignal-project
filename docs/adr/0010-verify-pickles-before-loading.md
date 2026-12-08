# ADR 0010: Verify every pickle's SHA-256 before loading it

- **Status**: Accepted by the project owner on 2026-12-08; implemented on `main` in 8dcf1ab
- **Date**: 2026-12-08
- **Decider**: the project owner

## Context

The served model, `ltr_model.joblib`, is a pickle (joblib). Loading a pickle runs code chosen by whoever wrote
the file. The app loaded it with `joblib.load(path)` (`PriorityRanker.load`) and only afterwards compared its
SHA-256 with the one recorded in the version's `registry_entry.json` (`model_consistency`, ADR 0009's explainer
check). A corrupted or swapped file was therefore unpickled before anything looked at it.

There were two pickle loads in the code: `PriorityRanker.load` (called by the explainer and by
`scripts/reproduce_artifact.py`) and `AnomalyDetector.load_model`, which nothing called. File hashing was written
four times: in the registry, in `model_consistency`, in the pipeline and in `scripts/reproduce_artifact.py`.

## Decision

1. **One module hashes and unpickles.** `app/integrity.py` has the only file-hashing function (`sha256_file`)
   and the only `joblib.load`. The registry, `model_consistency`, the pipeline and the reproduction script call
   it; their names and output (64 lowercase hex characters) are unchanged. A test scans `backend/app` and
   `scripts/` and fails on any other unpickling: `joblib.load` (also through `import joblib as x` or
   `from joblib import load`), `pickle.load`, `pickle.loads`, `pickle.Unpickler` and `pd.read_pickle`.
2. **Check, then load the same bytes.** `load_verified(path, expected_sha256)` reads the file once into memory,
   hashes those bytes, compares them with `hmac.compare_digest`, and unpickles the same bytes from memory. Holding
   one open file would not be enough: a file rewritten in place between the check and the load would load bytes
   that were never checked. The pickles are small (about 5 KB and 900 KB).
3. **The hash comes from the registry entry, by key.** The resolver reads `registry_entry.json` once and keeps,
   in `ActiveArtifact`, the SHA-256 recorded under `artifacts.model.sha256` for `ltr_model.joblib`. It looks the
   value up by that key and the file name, never through the recorded `path` (written on another machine, with
   Windows separators). A valid hash is exactly 64 lowercase hex characters, as `hexdigest` writes it.
4. **No hash, no load.** A missing `registry_entry.json`, a missing entry or value, or a malformed value raises
   `ArtifactResolutionError` when the model is required (at startup). A hash that does not match raises
   `ArtifactIntegrityError`, naming the file and the first 12 characters of both hashes, never a path.
   `PriorityRanker.load(path)` and `AnomalyDetector.load_model(path)` require `expected_sha256`; without it they
   raise before reading anything. There is no fallback that loads without a check.
5. **Startup verifies.** The lifespan resolves the version, then hashes every required pickle and compares it with
   its recorded hash. A corrupted or swapped model, or a version without a usable hash, stops startup, logged as
   `Refusing to start: <reason>`, like the other resolution failures of ADR 0009.
6. **The catalog alone needs no hash.** When only `planets.parquet` is required (the engine resolving for itself,
   the image check), a problem with the model's hash is kept and raised only when the hash is asked for.
7. **The anomaly model.** `AnomalyDetector.load_model` is unreachable from the served app: the pipeline, the API
   and the reproduction script fit a new detector and never load one. It now takes a required `expected_sha256`
   and loads through `load_verified` like the ranker, with no change to the resolver (`manifest.json` records no
   hash for `model.joblib`). This keeps rule 1 true without an exception, so the scan can guard it.
8. **`ARTIFACT_VERSION` is no longer a setting.** ADR 0009 refused it but kept a field so that a `.env` file
   setting it was refused too. The field is removed; a validator on `Settings` records that a `.env` file set the
   name, and startup refuses it from the environment or from `.env` with the same message as before.

The explainer's check that the model reproduces the catalog's scores is unchanged. It covers a different failure:
the right bytes of the wrong model for this catalog. It still disables explanations and makes `/ready` answer 503
while the catalog is served.

## Threat model

A hash stored next to the file it describes catches **corruption** (a truncated copy, a bad disk, a botched
transfer) and **accidental swaps** (the wrong model copied into a version directory, a file from another build).
It does **not** stop an attacker who can write to the artifacts directory: they can replace the model and its
entry in `registry_entry.json` together, and the check passes. Covering that needs a hash the attacker cannot
also change: hashes pinned in git and compared with the deployed files, hashes taken from the registry's promotion
history rather than from the version directory, or signed artifacts. That is later work (Prompt 18), not done
here.

## Later work

- **Promotion is not gated on hashes.** `ModelRegistry.register_version` writes `"sha256": None` for a model file
  that does not exist (`backend/app/ml/model_registry.py:363`), `_valid_entry` (`:186`) does not check the hash,
  and `_promote_locked` accepts any committed entry (`:426`). A version without hashes can therefore be promoted;
  the app then refuses to start on it, so nothing unverified is served, but the failure shows at the next restart
  rather than at promotion. Promotion should refuse a version whose required pickles lack a valid hash (Prompt 18).
  Several registry tests register placeholder files and promote them; they will need real files.
- **A tamper-resistant source for the hashes** (see the threat model; Prompt 18).
- **The reference models** `ltr_model_a.joblib`, `ltr_model_b.joblib` and the anomaly model `model.joblib` have
  no recorded hash. The served app never loads them; anything that starts loading them needs one first.

## Consequences

- A version directory must hold a `registry_entry.json` that records the model's SHA-256. The pipeline writes it
  (`register_version`) and the repository commits it; a hand-assembled version without it no longer starts.
- Tests that load a model by path pass its hash. Those that load `ltr_model_b.joblib` (no recorded hash; they test
  the score check, not integrity) measure the file at test time through one helper, `committed_hashes.py`.
- Startup reads the model twice (once to verify it, once to load it in the explainer), about 5 KB each time.

## Alternatives rejected

- **Hash after loading** (the previous behaviour): the code in the file has already run.
- **Open once, hash, `seek(0)`, load from the open file**: an in-place rewrite between the two reads would load
  unchecked bytes. Reading into memory removes the window.
- **Leave the anomaly model's loader as it was** because nothing calls it: an unchecked `joblib.load` in the app
  would be ready for the next caller, and the scan could not forbid unpickling outside `app/integrity.py`.
- **Gate promotion now**: it changes the registry's contract and its tests; it is recorded above as later work.
