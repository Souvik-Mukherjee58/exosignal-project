"""Unpickling appears only in app/integrity.py, where every load is checked against a SHA-256 first (ADR 0010).

A static scan of backend/app, scripts/ and backend/scripts (if present). It imports nothing from the app, so it
runs on any tree. The sources scanned in the scanner's own tests are SYNTHETIC TEST DATA.
"""

import ast
from pathlib import Path
from typing import Dict, List

import pytest

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
ALLOWED = BACKEND / "app" / "integrity.py"
ROOTS = [BACKEND / "app", REPO / "scripts", BACKEND / "scripts"]

# Module -> the attributes that unpickle.
UNSAFE = {
    "joblib": {"load"},
    "pickle": {"load", "loads", "Unpickler"},
    "_pickle": {"load", "loads", "Unpickler"},
    "cloudpickle": {"load", "loads"},
    "dill": {"load", "loads", "Unpickler"},
    "pandas": {"read_pickle"},
}


def unpickling_in(source: str) -> List[str]:
    """Every unpickling call or import in `source`, as 'line N: ...'. Aliases (import x as y) are followed."""
    tree = ast.parse(source)
    aliases: Dict[str, str] = {}
    found: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in UNSAFE:
                    aliases[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            module = node.module.split(".")[0]
            for alias in node.names:
                if module in UNSAFE and (alias.name in UNSAFE[module] or alias.name == "*"):
                    found.append(f"line {node.lineno}: from {node.module} import {alias.name}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            if node.attr in UNSAFE[aliases[node.value.id]]:
                found.append(f"line {node.lineno}: {node.value.id}.{node.attr}")
    return found


@pytest.mark.parametrize(
    "source",
    [
        "import joblib\njoblib.load('m')",
        "import joblib as jl\njl.load('m')",
        "from joblib import load\nload('m')",
        "from joblib import load as fetch\nfetch('m')",
        "import pickle\npickle.load(f)",
        "import pickle\npickle.loads(b)",
        "import pickle\npickle.Unpickler(f).load()",
        "from pickle import Unpickler",
        "import pandas as pd\npd.read_pickle('m')",
        "from pandas import read_pickle",
        "def f():\n    import joblib as j\n    return j.load('m')",
    ],
)
def test_the_scan_finds_every_form_of_unpickling(source: str) -> None:
    assert unpickling_in(source)


@pytest.mark.parametrize(
    "source",
    [
        "import joblib\njoblib.dump(x, 'm')",
        "from joblib import dump",
        "import json\njson.load(f)",
        "import pandas as pd\npd.read_parquet('p')",
    ],
)
def test_the_scan_does_not_flag_what_does_not_unpickle(source: str) -> None:
    assert unpickling_in(source) == []


def test_unpickling_appears_only_in_the_integrity_module() -> None:
    offenders = {
        path.relative_to(REPO).as_posix(): found
        for root in ROOTS
        if root.is_dir()
        for path in sorted(root.rglob("*.py"))
        if path != ALLOWED and (found := unpickling_in(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_the_integrity_module_holds_the_one_load() -> None:
    found = unpickling_in(ALLOWED.read_text(encoding="utf-8"))
    assert len(found) == 1 and found[0].endswith(": joblib.load"), found
