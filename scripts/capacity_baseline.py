#!/usr/bin/env python3
"""How many requests per second one backend container answers inside the latency budget (docs/design/d3-capacity.md).

    docker build -t exosignal-backend:capacity backend
    python scripts/capacity_baseline.py curve --hardware "CPU, RAM, OS" --out reports/capacity_baseline.json
    python scripts/capacity_baseline.py smoke --out smoke.json

`curve` offers a rising request rate to 1 and to 2 workers and reports the highest rate that meets the budget in
scripts/run_capacity_curve.py. `smoke` offers one fixed rate and exits 1 when the p95 exceeds the limit in
loadtest/ci_baseline.json; CI runs it. The server is the production image with the rate limiter off; k6 runs
loadtest/capacity.js in the server container's network. Both share one machine, so the load generator takes CPU too.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_capacity_curve import (  # noqa: E402
    K6_IMAGE,
    MIN_ACHIEVED_FRACTION,
    REPO_ROOT,
    SCRIPT,
    SLO_MAX_ERROR_RATE,
    SLO_P95_MS,
    meets_slo,
    stage_from_summary,
)

CI_BASELINE = REPO_ROOT / "loadtest" / "ci_baseline.json"
WARM_UP_RATE, WARM_UP_SECONDS = 50, 5


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


@contextlib.contextmanager
def server(image: str, workers: int) -> Iterator[str]:
    """The production image with `workers` processes; yields the container's name once /ready answers."""
    name = f"exosignal-capacity-{uuid.uuid4().hex[:8]}"
    _docker("run", "-d", "--name", name, "-e", "RATE_LIMIT_PER_MINUTE=0", "-e", f"WORKERS={workers}", image)
    try:
        deadline = time.monotonic() + 120
        # Every worker must be up: /ready alone is answered as soon as the first one is.
        while _logs(name).count("Application startup complete") < workers or not _ready(name):
            if time.monotonic() > deadline:
                raise RuntimeError(f"the server did not start: {_logs(name)[-2000:]}")
            time.sleep(0.5)
        yield name
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _logs(name: str) -> str:
    done = subprocess.run(["docker", "logs", name], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stdout + done.stderr


def _ready(name: str) -> bool:
    probe = ["docker", "exec", name, "curl", "-fs", "-o", "/dev/null", "http://localhost:8000/ready"]
    return subprocess.run(probe, capture_output=True).returncode == 0


def offer(name: str, rate: int, seconds: int) -> Dict[str, Any]:
    """Send `rate` requests per second to the container for `seconds`; the result as run_capacity_curve reports it."""
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o777)  # the k6 image runs as its own user
        subprocess.run(
            ["docker", "run", "--rm", "--network", f"container:{name}", "-v", f"{SCRIPT.parent}:/loadtest:ro",
             "-v", f"{tmp}:/out", K6_IMAGE, "run", "--quiet", "--no-usage-report",
             "-e", "BASE_URL=http://localhost:8000", "-e", f"RATE={rate}", "-e", f"DURATION={seconds}s",
             "--summary-export", "/out/summary.json", "/loadtest/capacity.js"],
            check=False, capture_output=True,
        )  # fmt: skip
        summary = Path(tmp) / "summary.json"
        if not summary.exists():
            raise RuntimeError(f"k6 wrote no summary at {rate} requests/s")
        return stage_from_summary(rate, json.loads(summary.read_text(encoding="utf-8")))


def curve(image: str, rates: Sequence[int], seconds: int, repeats: int) -> List[Dict[str, Any]]:
    results = []
    for repeat in range(1, repeats + 1):
        for workers in (1, 2):
            with server(image, workers) as name:
                offer(name, WARM_UP_RATE, WARM_UP_SECONDS)
                stages: List[Dict[str, Any]] = []
                for rate in rates:
                    stages.append(offer(name, rate, seconds))
                    print(f"repeat {repeat}, {workers} worker(s), {_line(stages[-1])}", flush=True)
                    if not meets_slo(stages[-1]):
                        break  # past the knee every higher rate is worse, and the backlog would spoil the next one
            passed = [s["target_rate_rps"] for s in stages if meets_slo(s)]
            results.append(
                {"workers": workers, "repeat": repeat, "capacity_rps": max(passed, default=0), "stages": stages}
            )
    return results


def _line(stage: Dict[str, Any]) -> str:
    return (
        f"{stage['target_rate_rps']} req/s: achieved {stage['achieved_rps']:.0f}, p50 {stage['p50_ms']:.1f} ms, "
        f"p95 {stage['p95_ms']:.1f} ms, errors {stage['error_rate']:.2%}, dropped {stage['dropped_iterations']}"
    )


def regressions(stages: Sequence[Dict[str, Any]], baseline: Dict[str, Any]) -> List[str]:
    """Why the smoke run fails against the baseline; empty when it passes. The p95 is the median of the repeats, so
    one slow moment of a shared runner does not fail the build."""
    found = []
    p95, limit = statistics.median(s["p95_ms"] for s in stages), baseline["p95_ms"] * baseline["max_ratio"]
    if p95 > limit:
        found.append(f"p95 {p95:.1f} ms is over the limit {limit:.1f} ms ({baseline['max_ratio']} x baseline)")
    errors = max(s["error_rate"] or 0.0 for s in stages)
    if errors > 0:
        found.append(f"error rate {errors:.2%}: no request may fail at this rate")
    achieved = statistics.median(s["achieved_rps"] / s["target_rate_rps"] for s in stages)
    if achieved < MIN_ACHIEVED_FRACTION:
        found.append(f"only {achieved:.0%} of the offered rate was served")
    return found


def smoke(image: str, baseline: Dict[str, Any]) -> List[Dict[str, Any]]:
    with server(image, baseline["workers"]) as name:
        offer(name, WARM_UP_RATE, WARM_UP_SECONDS)
        stages = []
        for _ in range(baseline["repeats"]):
            stages.append(offer(name, baseline["rate_rps"], baseline["seconds"]))
            print(_line(stages[-1]), flush=True)
    return stages


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["curve", "smoke"])
    parser.add_argument("--image", default="exosignal-backend:capacity")
    parser.add_argument("--rates", default="25,50,75,100,125,150,175,200,250,300")
    parser.add_argument("--seconds", type=int, default=10, help="curve: how long each rate is offered")
    parser.add_argument("--repeats", type=int, default=3, help="curve: how often the curve is measured")
    parser.add_argument("--hardware", default="", help="curve: CPU, RAM and OS of this machine, written to the result")
    parser.add_argument("--baseline", type=Path, default=CI_BASELINE, help="smoke: the baseline to compare with")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.mode == "curve" and not args.hardware:
        parser.error("curve needs --hardware")

    record: Dict[str, Any] = {"date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    failed: List[str] = []
    if args.mode == "curve":
        rates = [int(rate) for rate in args.rates.split(",")]
        runs = curve(args.image, rates, args.seconds, args.repeats)
        record |= {"hardware": args.hardware, "p95_budget_ms": SLO_P95_MS, "max_error_rate": SLO_MAX_ERROR_RATE,
                   "seconds_per_rate": args.seconds, "k6": K6_IMAGE, "runs": runs}  # fmt: skip
        for workers in (1, 2):
            found = ", ".join(str(r["capacity_rps"]) for r in runs if r["workers"] == workers)
            print(f"{workers} worker(s): highest rate inside the budget, per repeat: {found} req/s")
    else:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        stages = smoke(args.image, baseline)
        failed = regressions(stages, baseline)
        record |= {"baseline": baseline, "stages": stages, "regressions": failed}
    args.out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    for reason in failed:
        print(f"REGRESSION: {reason}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
