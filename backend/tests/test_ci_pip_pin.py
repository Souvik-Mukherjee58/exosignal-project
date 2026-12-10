"""CI installs one pinned pip version, never "whatever is newest".

`python -m pip install --upgrade pip` pulls a new pip the day one is released, so the same commit could install its
locked dependencies with a different resolver tomorrow. The pin is the pip version the dev locks already hold (pip-audit
-> pip-api -> pip), so installing a lock never swaps pip mid-job.
.github/workflows/guard.yml is protected and is not checked here (DECISIONS.md).
"""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
CI = BACKEND.parent / ".github" / "workflows" / "ci.yml"
DEV_LOCKS = ("requirements-dev.txt", "requirements-dev-win.txt")


def _locked_pip(lock: str) -> str:
    match = re.search(r"(?m)^pip==(\S+)", (BACKEND / lock).read_text(encoding="utf-8"))
    assert match, f"{lock} does not pin pip"
    return match.group(1)


PIP = _locked_pip(DEV_LOCKS[0])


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
    backend = BACKEND
    installs = _lock_installs(CI.read_text(encoding="utf-8"))
    pinning = [(command, lock) for command, lock in installs if re.search(r"(?m)^pip==", (backend / lock).read_text())]
    assert {lock for _, lock in pinning} == {"requirements-dev.txt", "requirements-dev-win.txt"}
    assert [command for command, _ in pinning if not command.startswith("python -m pip install")] == []


def test_both_dev_locks_pin_the_same_pip_as_ci() -> None:
    assert {lock: _locked_pip(lock) for lock in DEV_LOCKS} == {lock: PIP for lock in DEV_LOCKS}
