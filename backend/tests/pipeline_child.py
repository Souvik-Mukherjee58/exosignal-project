"""Child process for tests/test_pipeline_crashes.py (docs/design/d5-pipeline-crash-safety.md).

Usage: python tests/pipeline_child.py <artifacts_dir> <version> <raw.csv> <report.pickle> <kill point, or "none">
Runs the real build pipeline and dies at the kill point with the exit code CRASH: no cleanup runs, like a killed process.
Only the ranking benchmark is replaced, by the report that the reference build of the test computed: it takes 14 of the
build's 15 seconds and writes no file itself.
"""

import os
import pickle
import sys
from pathlib import Path

CRASH = 7
_die = os._exit  # immediate process exit: no cleanup handlers, no finally blocks, no atexit

# Kill points before the new version is complete, then after. "torn" ones die with half of the file written.
BEFORE_COMPLETE = ("model_torn", "parquet_torn", "before_manifest")
AFTER_COMPLETE = ("before_root_copies", "before_register", "before_promote", "after_promote")


def crash(*_args, **_kwargs):
    sys.stdout.flush()
    _die(CRASH)


def torn(real, path_of):
    """Let the real writer finish, cut its file in half, then die: the file as a killed writer leaves it."""

    def write_half_then_crash(*args, **kwargs):
        real(*args, **kwargs)
        path = Path(path_of(*args, **kwargs))
        os.truncate(path, path.stat().st_size // 2)
        crash()

    return write_half_then_crash


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/, so that `app` imports
    import pandas as pd

    from app import pipeline
    from app.ml.model_registry import ModelRegistry

    artifacts, version, raw, report, point = sys.argv[1:]
    recorded = pickle.loads(Path(report).read_bytes())  # written by the test itself
    pipeline.RankingBenchmarkSuite.run_benchmark = lambda self, *a, **k: recorded

    if point == "model_torn":
        pipeline.PriorityRanker.save = torn(pipeline.PriorityRanker.save, lambda self, path: path)
    elif point == "parquet_torn":
        pd.DataFrame.to_parquet = torn(pd.DataFrame.to_parquet, lambda self, path, **k: path)
    elif point == "before_manifest":
        pipeline.build_manifest = crash
    elif point == "before_root_copies":
        pipeline.write_root_importances = crash
    elif point == "before_register":
        pipeline.register_and_promote = crash
    elif point == "before_promote":
        ModelRegistry.promote = crash
    elif point == "after_promote":
        real = pipeline.register_and_promote

        def register_then_crash(**kwargs):
            real(**kwargs)
            crash()

        pipeline.register_and_promote = register_then_crash
    elif point != "none":
        raise ValueError(f"unknown kill point {point}")
    pipeline.build_artifacts(version=version, raw_path=raw, artifacts_dir=Path(artifacts))


if __name__ == "__main__":
    main()
