"""When the capacity smoke run of CI fails (scripts/capacity_baseline.py, docs/design/d3-capacity.md).

SYNTHETIC TEST DATA: the stages below are made up to exercise the comparison; they are not measurements.
"""

import importlib
import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

capacity = importlib.import_module("capacity_baseline")
BASELINE = {"p95_ms": 10.0, "max_ratio": 2.0}


def _stage(p95=10.0, errors=0.0, achieved=100.0):
    return {"target_rate_rps": 100, "p95_ms": p95, "error_rate": errors, "achieved_rps": achieved}


def test_the_baseline_itself_passes():
    assert capacity.regressions([_stage()] * 3, BASELINE) == []


def test_a_p95_over_the_limit_fails():
    (reason,) = capacity.regressions([_stage(p95=20.1)] * 3, BASELINE)
    assert "p95 20.1 ms is over the limit 20.0 ms" in reason


def test_one_slow_repeat_does_not_fail_but_two_do():
    assert capacity.regressions([_stage(), _stage(p95=90.0), _stage()], BASELINE) == []
    assert capacity.regressions([_stage(p95=90.0), _stage(p95=90.0), _stage()], BASELINE)


def test_any_failed_request_fails():
    assert capacity.regressions([_stage(), _stage(), _stage(errors=0.001)], BASELINE)


def test_a_server_that_does_not_keep_up_fails():
    assert capacity.regressions([_stage(achieved=94.0)] * 3, BASELINE)


def test_the_committed_baseline_is_complete_and_inside_the_budget():
    baseline = json.loads(capacity.CI_BASELINE.read_text(encoding="utf-8"))
    assert baseline.keys() >= {"workers", "rate_rps", "seconds", "repeats", "p95_ms", "max_ratio", "source"}
    assert baseline["repeats"] >= 3
    assert baseline["p95_ms"] * baseline["max_ratio"] < capacity.SLO_P95_MS
