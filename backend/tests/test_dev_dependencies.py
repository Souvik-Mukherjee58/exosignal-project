"""The approved dev tools are declared pinned, and random test order stays opt-in.

pytest-randomly shuffles every pytest run once it is installed. CI keeps its fixed order until the order-dependent
tests are found and fixed (item 5d), so pytest.ini blocks the plugin by default (addopts = -p no:randomly). The
seeded runs override addopts instead of adding a conflicting flag:
    python -m pytest -o addopts="" -p randomly -p no:cacheprovider --randomly-seed=<N> -q
The tests below prove both modes on a SYNTHETIC test module run in a subprocess.
"""

import configparser
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
SYNTHETIC_TESTS = 12  # SYNTHETIC TEST DATA: a module of trivial tests whose collected order is observed


def _pins(path: Path) -> dict[str, str]:
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([0-9][^\s#]*)", line)
        if match:
            pins[match.group(1).lower()] = match.group(2)
    return pins


def _collected(project: Path, *args: str) -> list[str]:
    """Test names in the order pytest would run them, collected in a subprocess."""
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *args],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    return [line.split("::")[-1] for line in run.stdout.splitlines() if "::" in line]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A copy of backend/pytest.ini next to a SYNTHETIC test module."""
    shutil.copy(BACKEND / "pytest.ini", tmp_path / "pytest.ini")
    body = "".join(f"def test_{i:02d}():\n    assert True\n\n\n" for i in range(SYNTHETIC_TESTS))
    (tmp_path / "test_synthetic_order.py").write_text(body, encoding="utf-8")
    return tmp_path


def test_the_approved_audit_and_order_tools_are_pinned_in_the_dev_requirements() -> None:
    pins = _pins(BACKEND / "requirements-dev.in")
    assert pins["pip-audit"] == "2.10.1"
    assert pins["pytest-randomly"] == "5.1.0"


def test_random_test_order_is_blocked_by_default_in_pytest_ini() -> None:
    config = configparser.ConfigParser()
    config.read(BACKEND / "pytest.ini", encoding="utf-8")
    assert config["pytest"]["addopts"].split() == ["-p", "no:randomly"]


def test_plain_pytest_keeps_file_order_and_the_seed_command_reorders(project: Path) -> None:
    if importlib.util.find_spec("pytest_randomly") is None:
        pytest.fail(
            "pytest-randomly is not installed in this environment: regenerate the dev lock with the lock workflow "
            "(lock.yml) and install backend/requirements-dev.txt"
        )
    file_order = [f"test_{i:02d}" for i in range(SYNTHETIC_TESTS)]
    assert _collected(project) == file_order  # plugin blocked by pytest.ini: file order, every run
    seeded = [_collected(project, "-o", "addopts=", "-p", "randomly", f"--randomly-seed={seed}") for seed in (1, 2)]
    assert all(sorted(order) == file_order for order in seeded)  # the same tests, reordered
    assert seeded[0] != file_order and seeded[1] != file_order
    assert seeded[0] != seeded[1]
