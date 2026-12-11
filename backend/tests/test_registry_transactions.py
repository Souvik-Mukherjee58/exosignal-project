"""Registry transactions (docs/adr/0008-registry-transactions.md).

active_version.txt is the single source of truth and a promotion's commit point; registry.json holds the
intent, the stored statuses and the history. Covered here: every failure point of a promotion, crashes at
each step (in child processes), recovery, cross-process serialisation, permissions, read guarantees and
which versions are visible.
"""

import json
import os
import stat
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Dict, List, Tuple

import filelock
import pytest

from app.ml import model_registry, registry_io
from app.ml.model_registry import ModelRegistry, PromotionNotPerformed, atomic_write_text

CHILD = Path(__file__).with_name("registry_child.py")
OLD, NEW, THIRD = "v1_test_old", "v1_test_new", "v1_test_third"


def _make_version(artifacts: Path, version: str) -> None:
    (artifacts / version).mkdir(parents=True)
    (artifacts / version / "ltr_model.joblib").write_bytes(f"model {version}".encode())
    (artifacts / version / "planets.parquet").write_bytes(f"parquet {version}".encode())


def _register(reg: ModelRegistry, artifacts: Path, version: str) -> None:
    reg.register_version(
        version=version,
        model_path=str(artifacts / version / "ltr_model.joblib"),
        parquet_path=str(artifacts / version / "planets.parquet"),
        training_config={},
        evaluation_metrics={},
    )


@pytest.fixture
def registry(tmp_path: Path) -> Tuple[ModelRegistry, Path]:
    artifacts = tmp_path / "artifacts"
    for version in (OLD, NEW):
        _make_version(artifacts, version)
    (artifacts / "active_version.txt").write_text(OLD)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (OLD, NEW):
        _register(reg, artifacts, version)
    return reg, artifacts


def _pointer(artifacts: Path) -> str:
    return (artifacts / "active_version.txt").read_text().strip()


def _saved(artifacts: Path) -> Dict[str, Any]:
    return json.loads((artifacts / "registry.json").read_text())


def _temporaries(artifacts: Path) -> List[Path]:
    return sorted(artifacts.rglob("*.tmp"))


def _child(artifacts: Path, scenario: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHILD), str(artifacts), scenario, *args], capture_output=True, text=True, timeout=120
    )


@pytest.fixture
def thread_errors(monkeypatch: pytest.MonkeyPatch) -> List[BaseException]:
    """Every exception that ends a thread (threading.excepthook); a test asserts this list is empty."""
    errors: List[BaseException] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))
    return errors


def _crashed(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 7, f"the child did not crash where planned: {result.returncode}\n{result.stderr}"


def _fail_fsync_dir_on_call(monkeypatch: pytest.MonkeyPatch, call: int) -> None:
    """A promotion fsyncs the directory after the intent (call 1), the pointer (2) and the finalisation (3)."""
    calls = {"n": 0}
    real = registry_io._fsync_dir

    def fsync_dir(directory: Path) -> None:
        calls["n"] += 1
        if calls["n"] == call:
            raise OSError("fsync of the directory failed")
        real(directory)

    monkeypatch.setattr(registry_io, "_fsync_dir", fsync_dir)


def _replace_then_raise(monkeypatch: pytest.MonkeyPatch, name: str, nth: int = 1) -> None:
    """The rename of `name` happens, then reports an error (an uncertain outcome)."""
    calls = {"n": 0}
    real = registry_io._replace

    def replace(src: Path, dst: Path) -> None:
        real(src, dst)
        if Path(dst).name == name:
            calls["n"] += 1
            if calls["n"] == nth:
                raise OSError("the rename reported an error after it happened")

    monkeypatch.setattr(registry_io, "_replace", replace)


def _fail_replace(monkeypatch: pytest.MonkeyPatch, name: str, nth: int = 1) -> None:
    """The rename of `name` does not happen."""
    calls = {"n": 0}
    real = registry_io._replace

    def replace(src: Path, dst: Path) -> None:
        if Path(dst).name == name:
            calls["n"] += 1
            if calls["n"] == nth:
                raise OSError("the rename failed")
        real(src, dst)

    monkeypatch.setattr(registry_io, "_replace", replace)


# ── the write primitive ─────────────────────────────────────────────────────────────────────────────


def test_concurrent_writers_use_private_temporary_files_and_never_mix_content(tmp_path: Path, thread_errors) -> None:
    """The bug of CI run 46118088343: two writers shared registry.tmp and produced 'Extra data'."""
    target = tmp_path / "registry.json"
    payloads = [json.dumps({"writer": w, "history": ["x" * (10 + 37 * w)] * (w + 1)}) for w in range(4)]
    seen: List[str] = []
    real_mkstemp = registry_io.tempfile.mkstemp

    def recording_mkstemp(*args: Any, **kwargs: Any) -> Tuple[int, str]:
        fd, name = real_mkstemp(*args, **kwargs)
        seen.append(name)
        return fd, name

    def writer(payload: str) -> None:
        for _ in range(25):
            try:
                atomic_write_text(target, payload)
            except PermissionError:  # Windows: a concurrent replace may refuse; nothing was committed
                pass  # (no lock here on purpose: this test is about the temporary files alone)

    registry_io.tempfile.mkstemp = recording_mkstemp
    try:
        threads = [threading.Thread(target=writer, args=(p,)) for p in payloads]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        registry_io.tempfile.mkstemp = real_mkstemp
    assert thread_errors == []
    assert len(seen) == 100 and len(set(seen)) == 100  # every write had its own temporary file
    assert all(Path(name).name.startswith("registry.json.") for name in seen)
    assert target.read_text() in payloads  # exactly one writer's complete content
    assert json.loads(target.read_text())
    assert not list(tmp_path.glob("*.tmp"))


def test_a_failed_directory_fsync_does_not_undo_a_completed_replace(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "active_version.txt"
    target.write_text("old")
    _fail_fsync_dir_on_call(monkeypatch, 1)
    assert atomic_write_text(target, "new") is model_registry.WriteOutcome.UNSYNCED
    assert target.read_text() == "new"
    assert not list(tmp_path.glob("*.tmp"))


# ── failure points of one promotion (in process) ────────────────────────────────────────────────────


def _assert_unchanged(reg: ModelRegistry, artifacts: Path, before: Dict[str, Any]) -> None:
    assert _pointer(artifacts) == OLD
    saved = _saved(artifacts)
    assert saved.get("pending") is None
    assert saved["promotion_history"] == before["promotion_history"]
    assert saved["versions"] == before["versions"]
    assert reg.get_version(NEW)["status"] != "production"
    assert reg.get_version(OLD)["status"] == "production"
    assert not _temporaries(artifacts)


def test_intent_write_failing_before_the_rename_changes_nothing(registry, monkeypatch) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _fail_replace(monkeypatch, "registry.json")
    with pytest.raises(OSError):
        reg.promote(NEW)
    _assert_unchanged(reg, artifacts, before)


@pytest.mark.parametrize("failure", ["rename reported an error after it happened", "directory fsync failed"])
def test_an_intent_that_may_not_be_durable_is_aborted_before_the_pointer(registry, monkeypatch, failure) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    if failure.startswith("rename"):
        _replace_then_raise(monkeypatch, "registry.json")
    else:
        _fail_fsync_dir_on_call(monkeypatch, 1)
    with pytest.raises(PromotionNotPerformed):
        reg.promote(NEW)
    _assert_unchanged(reg, artifacts, before)


def test_pointer_write_failing_before_the_rename_aborts_cleanly(registry, monkeypatch) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    real = model_registry.atomic_write_text

    def prepare_fails(path: Path, data: str):
        if path.name == "active_version.txt":
            raise OSError("no space left while preparing the pointer")
        return real(path, data)

    monkeypatch.setattr(model_registry, "atomic_write_text", prepare_fails)
    with pytest.raises(OSError):
        reg.promote(NEW)
    _assert_unchanged(reg, artifacts, before)


def _assert_live_but_unrecorded(reg: ModelRegistry, artifacts: Path, before: Dict[str, Any]) -> None:
    """Committed in this process: the pointer is new, the intent is kept, the old registry is NOT restored."""
    assert _pointer(artifacts) == NEW
    saved = _saved(artifacts)
    assert saved["pending"]["to_version"] == NEW and saved["pending"]["from_version"] == OLD
    assert saved["promotion_history"] == before["promotion_history"]
    assert reg.get_version(NEW)["status"] == "production"  # derived from the pointer
    assert reg.get_version(OLD)["status"] != "production"


def _assert_recovered_as_committed(reg: ModelRegistry, artifacts: Path, before: Dict[str, Any], txn: str) -> None:
    saved = _saved(artifacts)
    assert saved.get("pending") is None
    assert len(saved["promotion_history"]) == len(before["promotion_history"]) + 1
    assert saved["promotion_history"][-1]["txn_id"] == txn
    assert saved["promotion_history"][-1]["to_version"] == NEW
    assert saved["versions"][NEW]["status"] == "production"
    assert _pointer(artifacts) == NEW
    assert not _temporaries(artifacts)


@pytest.mark.parametrize("failure", ["rename reported an error after it happened", "directory fsync failed"])
def test_a_pointer_switch_of_uncertain_durability_is_live_and_never_rolled_back(registry, monkeypatch, failure):
    reg, artifacts = registry
    before = _saved(artifacts)
    if failure.startswith("rename"):
        _replace_then_raise(monkeypatch, "active_version.txt")
    else:
        _fail_fsync_dir_on_call(monkeypatch, 2)
    reg.promote(NEW, reason="uncertain")  # returns: the promotion is live
    _assert_live_but_unrecorded(reg, artifacts, before)
    txn = _saved(artifacts)["pending"]["txn_id"]
    monkeypatch.undo()
    reg.recover()
    _assert_recovered_as_committed(reg, artifacts, before, txn)


def test_a_failed_finalisation_leaves_a_live_promotion_for_recovery(registry, monkeypatch) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _fail_replace(monkeypatch, "registry.json", nth=2)  # 1: intent, 2: finalisation
    reg.promote(NEW, reason="finalise fails")
    _assert_live_but_unrecorded(reg, artifacts, before)
    txn = _saved(artifacts)["pending"]["txn_id"]
    monkeypatch.undo()
    _register(reg, artifacts, OLD)  # any next mutation recovers first
    _assert_recovered_as_committed(reg, artifacts, before, txn)


def test_a_finalisation_of_uncertain_durability_is_complete(registry, monkeypatch) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _fail_fsync_dir_on_call(monkeypatch, 3)
    reg.promote(NEW, reason="finalise unsynced")
    saved = _saved(artifacts)
    assert saved.get("pending") is None
    assert len(saved["promotion_history"]) == len(before["promotion_history"]) + 1
    assert _pointer(artifacts) == NEW


@pytest.mark.parametrize("fails", [2, 99])
def test_windows_rename_refusals(registry, monkeypatch, fails) -> None:
    """Windows: a reader holding the pointer open makes the rename refuse; only the rename is retried."""
    reg, artifacts = registry
    before = _saved(artifacts)
    calls = {"n": 0}
    real_replace = os.replace

    def refusing_replace(src, dst):
        if Path(dst).name == "active_version.txt" and calls["n"] < fails:
            calls["n"] += 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real_replace(src, dst)

    monkeypatch.setattr(registry_io.time, "sleep", lambda _s: None)
    monkeypatch.setattr(registry_io.os, "replace", refusing_replace)
    if os.name == "nt" and fails == 2:
        reg.promote(NEW)
        assert _pointer(artifacts) == NEW and calls["n"] == 2
        assert _saved(artifacts)["promotion_history"][-1]["to_version"] == NEW
    else:  # POSIX never retries; Windows gives up after the retries: a clean abort either way
        with pytest.raises(PermissionError):
            reg.promote(NEW)
        _assert_unchanged(reg, artifacts, before)


# ── crashes (child processes) and recovery ──────────────────────────────────────────────────────────


def test_intent_persisted_despite_a_failed_fsync_then_a_crash_is_aborted(registry) -> None:
    """Clarification 1: the intent's rename succeeded, its directory fsync failed, the process died."""
    reg, artifacts = registry
    before = _saved(artifacts)
    _crashed(_child(artifacts, "intent_unsynced_then_crash", NEW))
    on_disk = _saved(artifacts)  # a failed fsync does not mean the rename did not persist: it did
    assert on_disk["pending"]["to_version"] == NEW and on_disk["pending"]["from_version"] == OLD
    assert _pointer(artifacts) == OLD
    _register(reg, artifacts, NEW)  # the next mutation runs recovery
    after = _saved(artifacts)
    assert after.get("pending") is None
    assert after["promotion_history"] == before["promotion_history"]
    assert _pointer(artifacts) == OLD
    assert reg.get_active_version() == OLD and reg.get_version(OLD)["status"] == "production"
    assert not _temporaries(artifacts)


def test_a_crash_after_the_intent_is_aborted_by_recovery(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _crashed(_child(artifacts, "crash_after_intent", NEW))
    assert _saved(artifacts)["pending"]["to_version"] == NEW
    reg.recover()
    _assert_unchanged(reg, artifacts, before)


def test_a_crash_during_the_pointer_rename_is_aborted_and_its_temporary_file_removed(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _crashed(_child(artifacts, "crash_during_pointer_replace", NEW))
    assert [p.name.split(".")[0] for p in _temporaries(artifacts)] == ["active_version"]  # the orphan
    assert _pointer(artifacts) == OLD
    reg.recover()
    _assert_unchanged(reg, artifacts, before)


def test_a_crash_after_the_commit_is_completed_by_recovery(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _crashed(_child(artifacts, "crash_after_commit", NEW))
    _assert_live_but_unrecorded(reg, artifacts, before)
    txn = _saved(artifacts)["pending"]["txn_id"]
    reg.recover()
    _assert_recovered_as_committed(reg, artifacts, before, txn)
    reg.recover()  # idempotent
    assert len(_saved(artifacts)["promotion_history"]) == len(before["promotion_history"]) + 1


def test_a_crash_after_finalising_leaves_nothing_to_recover(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    _crashed(_child(artifacts, "crash_after_finalize", NEW))
    saved = _saved(artifacts)
    assert saved.get("pending") is None and _pointer(artifacts) == NEW
    reg.recover()
    assert _saved(artifacts) == saved
    assert len(saved["promotion_history"]) == len(before["promotion_history"]) + 1


def test_recovery_does_not_record_a_promotion_twice(registry) -> None:
    """A finalisation that was not durable can come back as a pending intent already in the history."""
    reg, artifacts = registry
    reg.promote(NEW, reason="recorded")
    saved = _saved(artifacts)
    saved["pending"] = dict(saved["promotion_history"][-1])
    (artifacts / "registry.json").write_text(json.dumps(saved))
    reg.recover()
    after = _saved(artifacts)
    assert after.get("pending") is None
    assert after["promotion_history"] == saved["promotion_history"]


def test_a_pointer_that_names_neither_side_wins(registry) -> None:
    reg, artifacts = registry
    _make_version(artifacts, THIRD)
    _register(reg, artifacts, THIRD)
    before = _saved(artifacts)
    _crashed(_child(artifacts, "crash_after_intent", NEW))
    (artifacts / "active_version.txt").write_text(THIRD)  # edited by hand meanwhile
    reg.recover()
    after = _saved(artifacts)
    assert after.get("pending") is None
    assert after["promotion_history"] == before["promotion_history"]  # no history is invented
    assert _pointer(artifacts) == THIRD and reg.get_version(THIRD)["status"] == "production"


def test_promoting_the_active_version_again_is_recorded_once(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    reg.promote(OLD, reason="again")
    assert _pointer(artifacts) == OLD
    assert len(_saved(artifacts)["promotion_history"]) == len(before["promotion_history"]) + 1


# ── serialisation ───────────────────────────────────────────────────────────────────────────────────


def test_concurrent_processes_serialise_every_promotion(registry) -> None:
    reg, artifacts = registry
    workers = [
        subprocess.Popen(
            [sys.executable, str(CHILD), str(artifacts), "promote_many", "5", NEW, OLD],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    for w in workers:
        _, err = w.communicate(timeout=180)
        assert w.returncode == 0, err
    saved = _saved(artifacts)
    history = saved["promotion_history"]
    assert len(history) == 20 and len({h["txn_id"] for h in history}) == 20
    assert saved.get("pending") is None
    assert history[-1]["to_version"] == _pointer(artifacts)
    production = [v for v in (OLD, NEW) if reg.get_version(v)["status"] == "production"]
    assert production == [_pointer(artifacts)]
    assert not _temporaries(artifacts)


def test_concurrent_rollbacks_and_promotions_keep_a_consistent_history(registry, thread_errors) -> None:
    reg, artifacts = registry
    reg.promote(NEW, reason="start")

    rolled_back: List[str] = []

    def work(i: int) -> None:
        r = ModelRegistry(artifacts_dir=str(artifacts))
        if i % 2:
            # D2 (docs/design/d2-safe-promotion.md): rollback pops the effective-version stack and is refused,
            # writing nothing, when the stack has one entry; so count the rollbacks that happened.
            target = r.rollback(reason=f"rollback {i}")
            if target is not None:
                rolled_back.append(target)
        else:
            r.promote(NEW if i % 4 else OLD, reason=f"promote {i}")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert thread_errors == []
    saved = _saved(artifacts)
    history = saved["promotion_history"]
    assert len({h["txn_id"] for h in history}) == len(history) == 1 + 6 + len(rolled_back)
    assert reg.verify_history().ok
    # The threads' order varies from run to run, so the count is pinned against the hash chain, an independent record.
    assert len(rolled_back) == sum(r["action"] == "rollback" for r in reg.history_records())
    for earlier, later in zip(history, history[1:]):
        assert later["from_version"] == earlier["to_version"]  # each promotion starts where the last ended
    assert history[-1]["to_version"] == _pointer(artifacts)
    assert saved.get("pending") is None


def test_the_same_operations_in_order_roll_back_exactly_four_times(registry) -> None:
    # The sequence above run sequentially, i = 0..11: the stack [OLD, NEW] -> promote OLD pushes, promoting the
    # top is a no-op, and a rollback with one entry left is refused.
    reg, artifacts = registry
    reg.promote(NEW, reason="start")
    results = []
    for i in range(12):
        if i % 2:
            results.append(reg.rollback(reason=f"rollback {i}"))
        else:
            reg.promote(NEW if i % 4 else OLD, reason=f"promote {i}")
    assert results == [NEW, OLD, None, OLD, None, OLD]
    assert len([r for r in results if r is not None]) == 4
    assert _pointer(artifacts) == OLD
    assert reg.verify_history().ok


def test_a_held_lock_times_out_and_changes_nothing(registry) -> None:
    reg, artifacts = registry
    before = _saved(artifacts)
    holder = subprocess.Popen(
        [sys.executable, str(CHILD), str(artifacts), "hold_lock", "30"], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(filelock.Timeout):
            ModelRegistry(artifacts_dir=str(artifacts), lock_timeout=0.2).promote(NEW)
    finally:
        holder.kill()
        holder.wait()
    _assert_unchanged(reg, artifacts, before)


# ── permissions ─────────────────────────────────────────────────────────────────────────────────────


def test_replaced_files_keep_readable_permissions(registry) -> None:
    reg, artifacts = registry
    pointer = artifacts / "active_version.txt"
    if os.name == "nt":  # Windows: only the read-only flag exists; the file must stay readable and writable
        reg.promote(NEW)
        assert os.access(pointer, os.R_OK) and os.access(pointer, os.W_OK)
        assert pointer.stat().st_mode & stat.S_IWRITE
        assert _pointer(artifacts) == NEW
    else:
        os.chmod(pointer, 0o640)
        reg.promote(NEW)
        assert stat.S_IMODE(pointer.stat().st_mode) == 0o640  # the target's mode is kept, not mkstemp's 0600
        assert stat.S_IMODE((artifacts / "registry.json").stat().st_mode) == 0o644
        pointer.unlink()
        reg.promote(OLD)
        assert stat.S_IMODE(pointer.stat().st_mode) == 0o644  # a new pointer is readable by other users
        assert _pointer(artifacts) == OLD


# ── reads ───────────────────────────────────────────────────────────────────────────────────────────


def test_each_read_derives_status_from_the_pointer_it_read(registry, monkeypatch) -> None:
    """A promotion lands between a call's pointer read and its index read: the call stays consistent."""
    reg, artifacts = registry
    reader = ModelRegistry(artifacts_dir=str(artifacts))
    real_load = reader._load_registry
    hooked = {"armed": True}

    def load_after_a_promotion() -> Dict[str, Any]:
        if hooked["armed"]:
            hooked["armed"] = False
            ModelRegistry(artifacts_dir=str(artifacts)).promote(NEW, reason="between the reads")
        return real_load()

    monkeypatch.setattr(reader, "_load_registry", load_after_a_promotion)
    active, versions = reader.list_versions_with_active()
    assert active == OLD  # the pointer this call read
    assert {v["version"]: v["status"] for v in versions}[OLD] == "production"
    assert [v["version"] for v in versions if v["status"] == "production"] == [OLD]
    assert _saved(artifacts)["versions"][NEW]["status"] == "production"  # while the index already says NEW

    hooked["armed"] = True
    ModelRegistry(artifacts_dir=str(artifacts)).promote(OLD, reason="back")
    monkeypatch.setattr(reader, "_load_registry", load_after_a_promotion)
    assert reader.get_version(OLD)["status"] == "production"  # derived from the pointer read in this call
    assert _pointer(artifacts) == NEW


def test_reads_under_concurrent_promotions_are_consistent_within_each_call(registry, thread_errors) -> None:
    reg, artifacts = registry
    stop = threading.Event()
    problems: List[str] = []
    writer_errors: List[BaseException] = []

    def writer() -> None:
        w = ModelRegistry(artifacts_dir=str(artifacts))
        try:
            for i in range(30):
                try:
                    w.promote(NEW if i % 2 == 0 else OLD, reason=f"load {i}")
                except PermissionError as exc:  # the documented Windows limitation; asserted below
                    writer_errors.append(exc)
        finally:
            stop.set()  # the readers must stop even if the writer fails (any other error: thread_errors)

    def reader() -> None:  # any exception (e.g. JSONDecodeError) ends the thread and lands in thread_errors
        r = ModelRegistry(artifacts_dir=str(artifacts))
        while not stop.is_set():
            active, versions = r.list_versions_with_active()
            production = [v["version"] for v in versions if v["status"] == "production"]
            if production != [active]:
                problems.append(f"list: active {active}, production {production}")
            version, entry = r.get_active_entry()
            if entry is None or entry["version"] != version or entry["status"] != "production":
                problems.append(f"active entry: {version} {entry and entry.get('status')}")

    threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert problems == []
    assert thread_errors == []  # no reader failed (e.g. JSONDecodeError, a refused open) and no other writer error
    if os.name == "nt":
        # ADR 0008, remaining limitation: under heavy concurrent reading the rename can exhaust its retries.
        # Only that error is allowed, and each such promotion must have aborted cleanly.
        for exc in writer_errors:
            assert isinstance(exc, PermissionError), repr(exc)
            frames = [f.name for f in traceback.extract_tb(exc.__traceback__)]
            assert "_replace" in frames, frames
    else:
        assert writer_errors == []
    reg.recover()  # completes a promotion whose record a refused write left incomplete
    saved = _saved(artifacts)
    assert saved.get("pending") is None
    assert len(saved["promotion_history"]) == 30 - len(writer_errors)  # every successful promotion recorded
    assert saved["promotion_history"][-1]["to_version"] == _pointer(artifacts)
    assert [v for v in (OLD, NEW) if reg.get_version(v)["status"] == "production"] == [_pointer(artifacts)]
    assert not _temporaries(artifacts)


def _refuse_opens(monkeypatch: pytest.MonkeyPatch, name: str, refusals: int) -> Dict[str, int]:
    """Opening `name` fails `refusals` times with PermissionError, as on Windows during a replace."""
    calls = {"opens": 0, "sleeps": 0}
    real_open = open

    def refusing_open(path, *args, **kwargs):
        if Path(path).name == name:
            calls["opens"] += 1
            if calls["opens"] <= refusals:
                raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(registry_io, "open", refusing_open, raising=False)
    monkeypatch.setattr(registry_io.time, "sleep", lambda _s: calls.__setitem__("sleeps", calls["sleeps"] + 1))
    return calls


def test_a_read_retries_only_the_open_after_transient_windows_refusals(registry, monkeypatch) -> None:
    reg, artifacts = registry
    calls = _refuse_opens(monkeypatch, "registry.json", refusals=2)
    if os.name == "nt":
        assert reg.get_version(OLD)["status"] == "production"
        assert calls == {"opens": 3, "sleeps": 2}  # two refusals, then the read succeeds
    else:  # POSIX: no retry; the error propagates unchanged
        with pytest.raises(PermissionError):
            reg.get_version(OLD)
        assert calls == {"opens": 1, "sleeps": 0}


def test_a_read_gives_up_after_five_attempts_with_the_permission_error(registry, monkeypatch) -> None:
    reg, artifacts = registry
    calls = _refuse_opens(monkeypatch, "active_version.txt", refusals=99)
    with pytest.raises(PermissionError):
        reg.get_active_version()
    assert calls["opens"] == (5 if os.name == "nt" else 1)


def test_a_refused_entry_is_an_error_not_an_absent_version(registry, monkeypatch) -> None:
    reg, artifacts = registry
    _refuse_opens(monkeypatch, "registry_entry.json", refusals=99)
    with pytest.raises(PermissionError):
        reg.get_version(NEW)


def test_malformed_content_is_never_retried(registry, monkeypatch) -> None:
    reg, artifacts = registry
    (artifacts / "registry.json").write_text("{not json")
    calls = _refuse_opens(monkeypatch, "registry.json", refusals=0)
    with pytest.raises(json.JSONDecodeError):
        reg.get_version(OLD)
    assert calls == {"opens": 1, "sleeps": 0}


def test_an_instance_never_answers_from_a_stale_copy(registry) -> None:
    reg, artifacts = registry
    reg.promote(OLD, reason="first")
    old_instance = ModelRegistry(artifacts_dir=str(artifacts))
    ModelRegistry(artifacts_dir=str(artifacts)).promote(NEW, reason="elsewhere")
    assert old_instance.get_active_version() == NEW
    assert old_instance.get_version(NEW)["status"] == "production"
    assert old_instance.get_version(OLD)["status"] == "archived"
    assert old_instance.promotion_history()[-1]["to_version"] == NEW
    assert [v["version"] for v in old_instance.list_versions() if v["status"] == "production"] == [NEW]


def test_integrity_validation_is_unaffected_by_an_interrupted_promotion(registry) -> None:
    reg, artifacts = registry
    clean = {v: reg.validate_integrity(v) for v in (OLD, NEW)}
    _crashed(_child(artifacts, "crash_after_intent", NEW))
    assert _saved(artifacts)["pending"] is not None  # before recovery
    assert {v: reg.validate_integrity(v) for v in (OLD, NEW)} == clean
    assert all(result["valid"] for result in clean.values())


# ── visibility of registered versions (clarification 2) ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        json.dumps({"version": "v1_test_other", "artifacts": {"model": {}, "parquet": {}}}),
        json.dumps({"version": THIRD, "artifacts": {"model": {}}}),
        json.dumps(["not", "an", "object"]),
    ],
)
def test_an_invalid_committed_entry_is_not_visible(registry, caplog, content) -> None:
    reg, artifacts = registry
    _make_version(artifacts, THIRD)
    (artifacts / THIRD / "registry_entry.json").write_text(content)
    assert reg.get_version(THIRD) is None
    assert THIRD not in [v["version"] for v in reg.list_versions()]
    assert "not visible" in caplog.text
    with pytest.raises(ValueError):
        reg.promote(THIRD)
    assert _pointer(artifacts) == OLD


def test_a_version_without_its_artifact_directory_cannot_be_registered(registry) -> None:
    reg, artifacts = registry
    with pytest.raises(ValueError):
        reg.register_version(THIRD, "m", "p", {}, {})
    assert reg.get_version(THIRD) is None
    assert THIRD not in _saved(artifacts)["versions"]


def test_a_crash_between_the_entry_and_the_index_leaves_a_complete_visible_version(registry) -> None:
    reg, artifacts = registry
    _make_version(artifacts, THIRD)
    _crashed(_child(artifacts, "crash_between_entry_and_index", THIRD))
    assert THIRD not in _saved(artifacts)["versions"]  # the index never heard of it
    entry = reg.get_version(THIRD)
    assert entry is not None and entry["status"] == "registered"
    assert entry["artifacts"]["model"]["sha256"] == ModelRegistry._compute_checksum(
        artifacts / THIRD / "ltr_model.joblib"
    )
    assert THIRD in [v["version"] for v in reg.list_versions()]
    reg.promote(THIRD, reason="usable")
    assert _pointer(artifacts) == THIRD


# ── the pipeline activates a build only through the registry ────────────────────────────────────────


def test_a_failed_registry_step_leaves_the_previous_version_active(tmp_path, monkeypatch) -> None:
    from app.pipeline import build_artifacts

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "active_version.txt").write_text("v_previous")

    def refuse(self, version: str, reason: str = "", actor: str = "", expected_active=None) -> None:
        raise OSError("promotion refused")

    monkeypatch.setattr(ModelRegistry, "promote", refuse)
    raw = Path(__file__).parent / "fixtures" / "fixture_raw_archive.csv"
    build_artifacts(version="v1_ci_fixture", raw_path=str(raw), artifacts_dir=artifacts)
    assert (artifacts / "v1_ci_fixture" / "planets.parquet").exists()  # the build itself completed
    assert (artifacts / "active_version.txt").read_text() == "v_previous"
