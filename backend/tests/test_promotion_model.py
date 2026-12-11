"""Model-based test of promotion (docs/design/d2-safe-promotion.md, "Rollback semantics" and "Test plan").

A hypothesis RuleBasedStateMachine drives the real registry (in a temporary directory) with random registrations,
promotions, rollbacks, file corruption, crashes before any write and recoveries, and compares it after
every step with a plain-Python reference model: a stack of effective versions (promote pushes, rollback pops).

Crashes here are in-process: SimulatedCrash derives from BaseException, so no `except Exception` in the registry can
swallow it, and it is raised *before* the chosen write happens. Real process kills are in test_promotion_crashes.py.
"""

import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Set

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from app.artifacts import resolve_active_artifact, verify_required_pickles
from app.ml import promotion_checks, promotion_history, registry_io
from app.ml.model_registry import ModelRegistry

VERSIONS = ("v_g", "v_a", "v_b", "v_c", "v_d")
LATE = ("v_e", "v_f")  # their directories exist from the start; the `register` rule registers them
ALL = VERSIONS + LATE
GENESIS = VERSIONS[0]
# One promotion writes, in order: [genesis append, if the history is empty], the intent, the pointer, the record
# append, the finalised registry.json (the design doc's P1-P5).
MAX_WRITES = 5


class SimulatedCrash(BaseException):
    """A crash before a write: never caught by the registry's `except Exception` handlers."""


class PromotionMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.root = Path(tempfile.mkdtemp(prefix="promotion-model-"))
        self.artifacts = self.root / "artifacts"
        self.stack: List[str] = []
        self.corrupted: Set[str] = set()
        self.crashed = False
        self.crash_at: Optional[int] = None
        self.registered: Set[str] = set()
        self.writes = 0
        self._real_replace = registry_io._replace
        self._real_write_all = promotion_history._write_all
        registry_io._replace = self._counting(self._real_replace)
        promotion_history._write_all = self._counting(self._real_write_all)

    def _counting(self, real):
        def write(*args):
            self.writes += 1
            if self.crash_at is not None and self.writes == self.crash_at:
                self.crash_at = None
                raise SimulatedCrash()
            return real(*args)

        return write

    def teardown(self) -> None:
        registry_io._replace = self._real_replace
        promotion_history._write_all = self._real_write_all
        shutil.rmtree(self.root, ignore_errors=True)

    @initialize()
    def setup(self) -> None:
        for version in ALL:
            (self.artifacts / version).mkdir(parents=True)
            # SYNTHETIC TEST DATA: placeholder bytes with real SHA-256 hashes.
            (self.artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC model {version}".encode())
            (self.artifacts / version / "planets.parquet").write_bytes(f"SYNTHETIC parquet {version}".encode())
        (self.artifacts / "active_version.txt").write_text(GENESIS)
        self.reg = ModelRegistry(artifacts_dir=str(self.artifacts))
        for version in VERSIONS:
            self.reg.register_version(
                version,
                str(self.artifacts / version / "ltr_model.joblib"),
                str(self.artifacts / version / "planets.parquet"),
                {},
                {},
            )
        self.registered = set(VERSIONS)
        self.stack = [GENESIS]

    @property
    def top(self) -> str:
        return self.stack[-1]

    @rule(version=st.sampled_from(LATE))
    def register(self, version: str) -> None:
        if version in self.registered:
            return
        self.reg.register_version(
            version,
            str(self.artifacts / version / "ltr_model.joblib"),
            str(self.artifacts / version / "planets.parquet"),
            {},
            {},
        )
        self.registered.add(version)
        self.crashed = False  # registering runs recovery first

    @rule(version=st.sampled_from(ALL))
    def promote(self, version: str) -> None:
        if version not in self.registered:
            try:
                self.reg.promote(version)
            except ValueError as refused:
                assert "not registered" in str(refused)
            else:
                raise AssertionError(f"promoting unregistered {version} was not refused")
            self.crashed = False
            return
        if version in self.corrupted and version != self.top:
            try:
                self.reg.promote(version)
            except promotion_checks.PromotionRefused:
                pass
            else:
                raise AssertionError(f"promoting corrupted {version} was not refused")
        else:
            self.reg.promote(version)
            if version != self.top:
                self.stack.append(version)
        self.crashed = False  # every mutation runs recovery first

    @rule()
    def rollback(self) -> None:
        if len(self.stack) < 2:
            assert self.reg.rollback() is None
        elif self.stack[-2] in self.corrupted:
            try:
                self.reg.rollback()
            except promotion_checks.PromotionRefused:
                pass
            else:
                raise AssertionError("rolling back to a corrupted version was not refused")
        else:
            assert self.reg.rollback() == self.stack[-2]
            self.stack.pop()
        self.crashed = False

    @rule(version=st.sampled_from(ALL[1:]))
    def corrupt(self, version: str) -> None:
        if version in self.stack:  # a version the stack can return to stays intact: rollback refusal is tested apart
            return
        if version not in self.registered:  # corruption is a change after registration
            return
        with open(self.artifacts / version / "ltr_model.joblib", "ab") as handle:
            handle.write(b"\0")
        self.corrupted.add(version)

    @precondition(lambda self: not self.crashed)
    @rule(version=st.sampled_from(VERSIONS), at=st.integers(min_value=1, max_value=MAX_WRITES))
    def crash_during_promote(self, version: str, at: int) -> None:
        if version == self.top or version in self.corrupted:
            return
        self.reg.recover()  # nothing pending, so the counted writes below are the promotion's own
        history = self.artifacts / "promotion_history.jsonl"
        history_empty = not history.exists() or history.stat().st_size == 0  # genesis will be written first
        pointer_write = 3 if history_empty else 2  # 1-based position of the pointer switch among the writes
        self.writes = 0
        self.crash_at = at
        try:
            self.reg.promote(version)
        except SimulatedCrash:
            self.crashed = True
        self.crash_at = None
        if at > pointer_write:
            self.stack.append(version)  # the pointer switch happened (or no crash at all): the promotion is live

    @rule()
    def recover(self) -> None:
        self.reg.recover()
        self.crashed = False

    @invariant()
    def pointer_is_the_model_top(self) -> None:
        if hasattr(self, "reg"):
            assert (self.artifacts / "active_version.txt").read_text().strip() == self.top

    @invariant()
    def history_verifies_and_the_served_version_passes_its_hashes(self) -> None:
        if not hasattr(self, "reg") or self.crashed:
            return
        report = self.reg.verify_history()
        assert report.ok, report.problem
        verify_required_pickles(resolve_active_artifact(self.artifacts))


PromotionMachine.TestCase.settings = settings(
    derandomize=True, max_examples=50, stateful_step_count=20, deadline=None, database=None
)
TestPromotionModel = PromotionMachine.TestCase
