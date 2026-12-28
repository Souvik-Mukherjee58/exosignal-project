"""Operate the model registry safely (docs/design/d2-safe-promotion.md, F6).

    python -m app.registry_cli <command> --registry-dir DIR [options]

Commands: promote VERSION --expected-active V; rollback --expected-active V; history [--legacy]; verify; init;
compare A B. Exit codes: 0 ok; 1 refused by a check, a threshold or an empty rollback stack; 2 usage, including a
refused registry directory; 3 compare-and-swap conflict; 4 history chain broken or out of sync with the pointer.

The registry directory is required and may not be the repository's committed backend/artifacts: deployments keep
the registry on a writable volume, and a promotion takes effect when the app restarts (DEPLOY.md).
"""

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

from app.log_context import JSONFormatter
from app.ml.model_registry import ModelRegistry, RegistryConflict
from app.ml.promotion_checks import PromotionRefused, RegistrationRefused
from app.ml.promotion_history import HistoryBroken
from app.ml.registry_compare import compare_versions

OK, REFUSED, USAGE, CONFLICT, BROKEN = 0, 1, 2, 3, 4
COMMITTED_ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.registry_cli", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--registry-dir", required=True, help="the registry directory (never the committed one)")
        return sub

    promote = command("promote", "make VERSION active, if --expected-active is active now")
    promote.add_argument("version")
    rollback = command("rollback", "go back to the version below the top of the history's stack")
    for sub in (promote, rollback):
        sub.add_argument("--expected-active", required=True, help="the version you believe is active")
        sub.add_argument("--reason", default="")
        sub.add_argument("--actor", default="")
    rollback.add_argument("--to", help="incident path: the version to roll back to (needs --broken-history-ack)")
    rollback.add_argument("--broken-history-ack", help="incident path: the reason; only when verify reports exit 4")
    promote.add_argument(
        "--require-compare-threshold",
        type=float,
        help="refuse unless Spearman(active, VERSION) of priority_rank is at least this value",
    )
    command("history", "print the hash-chained history, oldest first").add_argument(
        "--legacy", action="store_true", help="print the old list kept in registry.json instead"
    )
    command("verify", "check the chain, its agreement with the pointer, and the active version's files")
    command("init", "write the genesis record from the current pointer, if the history is empty").add_argument(
        "--actor", default=""
    )
    compare = command("compare", "compare the rankings of two versions")
    compare.add_argument("version_a")
    compare.add_argument("version_b")
    return parser


def _require_registered(reg: ModelRegistry, *versions: str) -> None:
    for version in versions:
        if reg.get_version(version) is None:
            raise ValueError(f"Version '{version}' is not registered in the model registry")


def _promote(reg: ModelRegistry, args: argparse.Namespace) -> int:
    if args.require_compare_threshold is not None:
        _require_registered(reg, args.expected_active, args.version)
        result = compare_versions(reg.artifacts_dir, args.expected_active, args.version)
        spearman = result["spearman"]
        if spearman is None or spearman < args.require_compare_threshold:
            print(
                f"refused: Spearman({args.expected_active}, {args.version}) = {spearman}, "
                f"below the required {args.require_compare_threshold}",
                file=sys.stderr,
            )
            return REFUSED
    reg.promote(args.version, reason=args.reason, actor=args.actor, expected_active=args.expected_active)
    print(f"promoted {args.version} (was {args.expected_active}); it takes effect when the app restarts")
    return OK


def _rollback(reg: ModelRegistry, args: argparse.Namespace) -> int:
    if (args.to is None) != (args.broken_history_ack is None):
        print("usage: --to and --broken-history-ack go together (the incident path)", file=sys.stderr)
        return USAGE
    if args.to is not None:
        reg.rollback_past_broken_history(args.to, args.expected_active, args.broken_history_ack, actor=args.actor)
        print(f"incident rollback to {args.to} (was {args.expected_active}); a new history chain starts")
        return OK
    target = reg.rollback(reason=args.reason, actor=args.actor, expected_active=args.expected_active)
    if target is None:
        print("refused: the history has one entry, so there is nothing to roll back to", file=sys.stderr)
        return REFUSED
    print(f"rolled back to {target} (was {args.expected_active}); it takes effect when the app restarts")
    return OK


def _history(reg: ModelRegistry, args: argparse.Namespace) -> int:
    for record in reg.legacy_history() if args.legacy else reg.history_records():
        print(json.dumps(record, sort_keys=True))
    return OK


def _verify(reg: ModelRegistry, args: argparse.Namespace) -> int:
    report = reg.verify_history()
    if not report.ok:
        print(f"broken: {report.problem}", file=sys.stderr)
        return BROKEN
    print("ok")
    return OK


def _init(reg: ModelRegistry, args: argparse.Namespace) -> int:
    reg.init_history(actor=args.actor)
    print(f"{len(reg.history_records())} history record(s)")
    return OK


def _compare(reg: ModelRegistry, args: argparse.Namespace) -> int:
    _require_registered(reg, args.version_a, args.version_b)
    print(json.dumps(compare_versions(reg.artifacts_dir, args.version_a, args.version_b), indent=2))
    return OK


COMMANDS: Dict[str, Callable[[ModelRegistry, argparse.Namespace], int]] = {
    "promote": _promote,
    "rollback": _rollback,
    "history": _history,
    "verify": _verify,
    "init": _init,
    "compare": _compare,
}


def main(argv: Optional[List[str]] = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as stop:  # argparse: --help exits 0, a usage error 2
        return OK if stop.code in (0, None) else USAGE
    registry_dir = Path(args.registry_dir).resolve()
    if registry_dir == COMMITTED_ARTIFACTS.resolve():
        print(f"refused: {registry_dir} is the repository's committed artifacts; use a writable copy", file=sys.stderr)
        return USAGE
    if not registry_dir.is_dir():
        print(f"refused: {registry_dir} is not a directory", file=sys.stderr)
        return USAGE
    reg = ModelRegistry(artifacts_dir=str(registry_dir))
    try:
        return COMMANDS[args.command](reg, args)
    except RegistryConflict as conflict:
        print(f"conflict: {conflict}", file=sys.stderr)
        return CONFLICT
    except HistoryBroken as broken:
        print(f"broken: {broken}", file=sys.stderr)
        return BROKEN
    except (PromotionRefused, RegistrationRefused, ValueError) as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    log = logging.StreamHandler(sys.stderr)  # the same JSON events as the app; stdout stays the command's output
    log.setFormatter(JSONFormatter(datefmt="%Y-%m-%dT%H:%M:%S"))
    logging.basicConfig(level=logging.INFO, handlers=[log])
    raise SystemExit(main())
