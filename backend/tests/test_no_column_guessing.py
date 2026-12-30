"""The API and query layers read catalog columns by their one canonical name; they never guess (docs/adr/0011).

A static scan of backend/app/api and backend/app/services. It imports nothing from the app, so it runs on any tree.
The catalog's column names come from the committed planets.parquet itself (measured, not copied from the code),
plus the optional columns. The sources in the scanner's own tests are SYNTHETIC TEST DATA.

Flagged:
- `_first_number` (first present of several columns) and `in table_cols` / `in self.columns` (presence checks);
- `x.get(<column A>, <anything naming column B>)` and `x.get(A) or x.get(B)`: a fallback from one column to another;
- one call that names two or more catalog columns as plain string arguments, such as `_true_flag(row, A, B)`;
- `<reads A> if <test on A> else <reads B>`: a fallback written as a conditional expression.

Documented exceptions:
- `rank_for_response` in app/api/mappers.py: a named rule that reads two different quantities on purpose (ADR 0011,
  known defects), not a guess at which column exists.
- app/services/data_cleaning.py: it cleans the raw NASA archive download at build time, whose columns differ between
  the TAP and the legacy CSV source; it never reads the served catalog.
"""

import ast
from pathlib import Path
from typing import List, Set

import pyarrow.parquet as pq
import pytest

BACKEND = Path(__file__).resolve().parent.parent
ROOTS = [BACKEND / "app" / "api", BACKEND / "app" / "services"]
COMMITTED = BACKEND / "artifacts"
VERSION = (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
COLUMNS: Set[str] = set(pq.read_schema(COMMITTED / VERSION / "planets.parquet").names) | {
    "mass_source",
    "mass_is_estimated",
    "hz_extrapolated",
}
ALLOWED_FUNCTIONS = {"rank_for_response"}
RAW_INPUT_FILES = {BACKEND / "app" / "services" / "data_cleaning.py"}


def _columns_named(node: ast.AST) -> Set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and n.value in COLUMNS}


def _get_column(node: ast.AST) -> str:
    """The column of a `<x>.get("<column>", ...)` call, or ''."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value in COLUMNS
    ):
        return str(node.args[0].value)
    return ""


def _allowed_lines(tree: ast.AST) -> Set[int]:
    lines: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ALLOWED_FUNCTIONS:
            lines |= set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def column_guesses_in(source: str) -> List[str]:
    """Every column guess in `source`, as 'line N: ...'."""
    tree = ast.parse(source)
    allowed = _allowed_lines(tree)
    found: List[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if line in allowed:
            continue
        if isinstance(node, ast.Name) and node.id == "_first_number":
            found.append(f"line {line}: _first_number")
        elif isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
            for right in node.comparators:
                if (isinstance(right, ast.Name) and right.id == "table_cols") or (
                    isinstance(right, ast.Attribute)
                    and right.attr == "columns"
                    and isinstance(right.value, ast.Name)
                    and right.value.id == "self"
                ):
                    found.append(f"line {line}: presence check in {ast.unparse(right)}")
        elif isinstance(node, ast.Call):
            column = _get_column(node)
            if column and len(node.args) > 1 and _columns_named(node.args[1]) - {column}:
                found.append(f"line {line}: .get({column!r}, <another column>)")
            constants = [a.value for a in node.args if isinstance(a, ast.Constant) and a.value in COLUMNS]
            if len(set(constants)) >= 2 and not _get_column(node):
                found.append(f"line {line}: one call names columns {sorted(set(constants))}")
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            gets = {_get_column(v) for v in node.values} - {""}
            if len(gets) >= 2:
                found.append(f"line {line}: .get(...) or .get(...) over {sorted(gets)}")
        elif isinstance(node, ast.IfExp):
            primary = _columns_named(node.test) | _columns_named(node.body)
            other = _columns_named(node.orelse) - primary
            if primary and other:
                found.append(f"line {line}: conditional fallback from {sorted(primary)} to {sorted(other)}")
    return found


@pytest.mark.parametrize(
    "source",
    [
        "x = _first_number(row, 'priority_score', 'ml_priority_score')",
        "if 'priority_rank' in table_cols: pass",
        "class E:\n    def f(self):\n        return 'tsm' in self.columns",
        "v = row.get('priority_score', row.get('ml_priority_score'))",
        "v = row.get('target_priority_score') or row.get('heuristic_habitability_score')",
        "v = _true_flag(row, 'already_observed_jwst', 'is_jwst_target')",
        "v = row['priority_rank'] if row.get('priority_rank') is not None else row['ml_rank']",
    ],
)
def test_the_scan_finds_every_form_of_column_guessing(source: str) -> None:
    assert column_guesses_in(source)


@pytest.mark.parametrize(
    "source",
    [
        "v = row.get('priority_score')",
        "v = _float_or_none(row.get('priority_score')) if ranked else None",
        "v = row.get('planet_name', '')",
        "def rank_for_response(row):\n    return row.get('unobserved_rank') or row.get('priority_rank')",
    ],
)
def test_the_scan_does_not_flag_plain_reads(source: str) -> None:
    assert column_guesses_in(source) == []


def test_the_api_and_query_layers_do_not_guess_columns() -> None:
    offenders = {
        path.relative_to(BACKEND).as_posix(): found
        for root in ROOTS
        for path in sorted(root.rglob("*.py"))
        if path not in RAW_INPUT_FILES and (found := column_guesses_in(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}
