"""The SHA-256 of a committed artifact file (or of a byte-for-byte copy of one), measured at test time.

For the model-consistency tests only. They load ltr_model_b.joblib, the feature-ablation model of the same build,
to show that the explainer's score check catches the wrong model. That file has no recorded SHA-256 (manifest.json
records none), and these tests are not integrity tests, so they measure the file they load. The integrity tests
(test_pickle_integrity.py) never use this: they compare against hashes recorded in registry_entry.json, or against
SYNTHETIC TEST DATA hashed on creation.
"""

import hashlib
from pathlib import Path
from typing import Union


def hash_of_committed_file(path: Union[str, Path]) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
