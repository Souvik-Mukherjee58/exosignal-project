"""The append-only, hash-chained promotion history (docs/design/d2-safe-promotion.md, F3 and F7).

One JSON object per line in <registry>/promotion_history.jsonl. Each record's `hash` is the SHA-256 of its canonical
JSON without `hash`; `prev_hash` is the previous record's `hash` (64 zeros for seq 1). A line is appended with one
write and an fsync, so a crash can leave at most a partial last line, which `repair_torn_tail` removes. Complete
lines are never rewritten. Every method that writes is called with the registry lock held.
"""

import datetime
import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.ml.promotion_checks import PromotionRefused, check_promotable
from app.ml.registry_io import _fsync_dir

HISTORY_FILE = "promotion_history.jsonl"
ZERO_HASH = "0" * 64
ACTIONS = ("genesis", "promote", "rollback")


class HistoryBroken(RuntimeError):
    """The history does not verify; promote and rollback refuse until it is resolved (runbook; decision D2-Q2)."""


@dataclass(frozen=True)
class HistoryReport:
    ok: bool
    problem: str = ""
    first_bad_seq: Optional[int] = None


def record_hash(record: Dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _write_all(fd: int, data: bytes) -> None:
    """Write every byte of `data` to `fd`. A seam: the crash tests stop it half way."""
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


class PromotionHistory:
    def __init__(self, path: Path) -> None:
        self.path = path

    def exists(self) -> bool:
        return self.path.exists()

    def _read(self) -> Tuple[List[bytes], bytes]:
        """The complete lines (without "\\n") and the torn tail after the last "\\n" (b"" if none)."""
        data = self.path.read_bytes() if self.path.exists() else b""
        cut = data.rfind(b"\n") + 1
        return data[:cut].splitlines(), data[cut:]

    def records(self) -> List[Dict[str, Any]]:
        """The complete records, parsed; a line that does not parse is returned as {} (verify reports it)."""
        parsed = []
        for line in self._read()[0]:
            try:
                value = json.loads(line)
            except ValueError:
                value = {}
            parsed.append(value if isinstance(value, dict) else {})
        return parsed

    def check_chain(self) -> HistoryReport:
        """Read-only: every line parses, seq counts from 1, each prev_hash and hash match."""
        lines, tail = self._read()
        previous = ZERO_HASH
        for seq, record in enumerate(self.records(), start=1):
            if record.get("seq") != seq or record.get("action") not in ACTIONS:
                return HistoryReport(False, f"record {seq} is malformed or out of order", seq)
            if record.get("prev_hash") != previous or record.get("hash") != record_hash(record):
                return HistoryReport(False, f"record {seq} does not match its hash chain", seq)
            previous = record["hash"]
        if tail:
            return HistoryReport(False, f"a partial last line ({len(tail)} bytes): run recovery", len(lines) + 1)
        return HistoryReport(True)

    def has_txn(self, txn_id: str) -> bool:
        return any(record.get("txn_id") == txn_id for record in self.records())

    def repair_torn_tail(self) -> int:
        """Remove a partial last line (a crash during an append); return how many bytes were removed."""
        lines, tail = self._read()
        if not tail:
            return 0
        with open(self.path, "r+b") as handle:
            handle.truncate(sum(len(line) + 1 for line in lines))
            handle.flush()
            os.fsync(handle.fileno())
        return len(tail)

    def append(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        """Append one record (seq, prev_hash and hash are added) with one write and an fsync; return it."""
        records = self.records()
        record = dict(fields, seq=len(records) + 1, prev_hash=records[-1]["hash"] if records else ZERO_HASH)
        record["hash"] = record_hash(record)
        created = not self.path.exists()
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
        try:
            _write_all(fd, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        if created:
            _fsync_dir(self.path.parent)  # POSIX: make the new file's directory entry durable
        return record


def _hashes(entry: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    artifacts = (entry or {}).get("artifacts", {})
    return {role: (artifacts.get(role) or {}).get("sha256") for role in ("model", "parquet")}


def genesis_record(version: str, entry: Optional[Dict[str, Any]], actor: str) -> Dict[str, Any]:
    """The first record of a deployment's history, bootstrapped from its current pointer (design doc, Migration)."""
    hashes = _hashes(entry)
    return {
        "action": "genesis",
        "version": version,
        "previous": None,
        "model_sha256": hashes["model"],
        "parquet_sha256": hashes["parquet"],
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "actor": actor,
        "reason": "bootstrapped from the existing pointer",
        "txn_id": uuid.uuid4().hex,
    }


def record_from_txn(txn: Dict[str, Any]) -> Dict[str, Any]:
    """The history record of a committed promotion or rollback, from its intent (so recovery can write it too)."""
    hashes = txn.get("hashes") or {}
    return {
        "action": txn.get("action", "promote"),
        "version": txn["to_version"],
        "previous": txn.get("from_version"),
        "model_sha256": hashes.get("model"),
        "parquet_sha256": hashes.get("parquet"),
        "at": txn["timestamp"],
        "actor": txn.get("actor", ""),
        "reason": txn.get("reason", ""),
        "txn_id": txn["txn_id"],
    }


def effective_stack(records: List[Dict[str, Any]]) -> List[str]:
    """Replay the history (design doc, "Rollback semantics"): genesis starts the stack, promote pushes (the current
    top again is a no-op), rollback pops and must land on its recorded version. The active version is the top."""
    stack: List[str] = []
    for seq, record in enumerate(records, start=1):
        action, version = record.get("action"), str(record.get("version"))
        if action == "genesis":
            stack = [version]
        elif action == "promote" and (not stack or stack[-1] != version):
            stack.append(version)
        elif action == "rollback":
            if len(stack) < 2 or stack[-2] != version:
                raise HistoryBroken(f"record {seq} rolls back to {version!r}, which is not the version below the top")
            stack.pop()
    return stack


def verify_history(
    history: PromotionHistory,
    index: Dict[str, Any],
    pointer: Optional[str],
    entry_of: Callable[[str], Optional[Dict[str, Any]]],
    artifacts_dir: Path,
) -> HistoryReport:
    """The chain, its last record against the pointer, and the active version's files against their record."""
    if not history.exists():
        if index.get("history_chain"):
            return HistoryReport(False, "the history file is missing, but this registry has written one")
        return HistoryReport(True)  # a deployment that has never promoted: nothing to verify yet
    report = history.check_chain()
    if not report.ok:
        return report
    records = history.records()
    if records and records[-1].get("version") != pointer:
        last = records[-1].get("version")
        return HistoryReport(False, f"the last record names {last!r}, but the pointer names {pointer!r}", len(records))
    if pointer:
        entry = entry_of(pointer)
        if entry is None:
            return HistoryReport(False, f"the pointer names {pointer!r}, which is not registered")
        try:
            check_promotable(artifacts_dir, pointer, entry)
        except PromotionRefused as refused:
            return HistoryReport(False, str(refused))
    return HistoryReport(True)
