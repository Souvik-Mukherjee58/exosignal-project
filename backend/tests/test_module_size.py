"""Every module under backend/app has at most 300 lines, with no exception list.

The second test keeps it that way: this module may define only MAX_LINES and APP, and may name no individual
file, so an exception cannot be added here without failing it.
"""

import ast
from pathlib import Path

MAX_LINES = 300
APP = Path(__file__).resolve().parents[1] / "app"


def _line_counts() -> dict[str, int]:
    return {
        path.relative_to(APP).as_posix(): len(path.read_text(encoding="utf-8").splitlines())
        for path in sorted(APP.rglob("*.py"))
    }


def test_every_app_module_has_at_most_300_lines() -> None:
    counts = _line_counts()
    assert len(counts) > 50  # the walk found the package (57 modules when this test was written)
    assert {name: n for name, n in counts.items() if n > MAX_LINES} == {}


def test_the_size_rule_has_no_exception_list() -> None:
    assert MAX_LINES == 300
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    assert names == {"MAX_LINES", "APP"}
    strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    named_files = {s for s in strings if s.endswith(".py")} - {"*.py", ".py"}
    assert named_files == set()
    functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert functions == {
        "_line_counts",
        "test_every_app_module_has_at_most_300_lines",
        "test_the_size_rule_has_no_exception_list",
    }
