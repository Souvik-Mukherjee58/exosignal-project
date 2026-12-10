"""CI installs one pinned pip version, never "whatever is newest".

`python -m pip install --upgrade pip` pulls a new pip the day one is released, so the same commit could install its
locked dependencies with a different resolver tomorrow. The pin is the version a CI log showed being used
(run 48411852744: "Requirement already satisfied: pip ... (26.3)" on Linux and Windows).
.github/workflows/guard.yml is protected and is not checked here (DECISIONS.md).
"""

import re
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
PIP = "26.3"


def _pip_installs(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.search(r"pip install\b.*\bpip\b(?!-)", line)]


def test_ci_never_upgrades_pip_to_whatever_is_newest() -> None:
    assert "--upgrade pip" not in CI.read_text(encoding="utf-8")


def test_every_ci_job_installs_the_same_pinned_pip() -> None:
    installs = _pip_installs(CI.read_text(encoding="utf-8"))
    assert len(installs) == 5  # the five jobs that install Python packages
    assert set(installs) == {f"python -m pip install pip=={PIP}"}


def test_the_pin_finder_sees_an_unpinned_upgrade() -> None:
    assert _pip_installs("  run: |\n    python -m pip install --upgrade pip\n    pip install pip-audit==1\n") == [
        "python -m pip install --upgrade pip"
    ]


def _lock_installs(text: str) -> list[tuple[str, str]]:
    """(command, lock file) for every `pip install ... -r <file>` line."""
    found = []
    for line in text.splitlines():
        match = re.search(r"pip install\b.*\s-r\s+(\S+)", line)
        if match:
            found.append((line.strip(), match.group(1)))
    return found


def test_a_lock_that_pins_pip_itself_is_installed_through_python_m_pip() -> None:
    # The dev locks pin pip (pip-audit -> pip-api -> pip). On Windows, pip.exe refuses to replace itself
    # ("ERROR: To modify pip, please run the following command: ... -m pip install ..."), so those installs
    # must start pip as `python -m pip`.
    backend = CI.parents[2] / "backend"
    installs = _lock_installs(CI.read_text(encoding="utf-8"))
    pinning = [(command, lock) for command, lock in installs if re.search(r"(?m)^pip==", (backend / lock).read_text())]
    assert {lock for _, lock in pinning} == {"requirements-dev.txt", "requirements-dev-win.txt"}
    assert [command for command, _ in pinning if not command.startswith("python -m pip install")] == []
