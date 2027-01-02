"""scripts/verify_two_machines.py shows every answer it rejects before it fails (docs/design/two-machines.md)."""

import importlib
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

check = importlib.import_module("verify_two_machines")
GOOD = check.Answer(200, "machine-1", b"{}", headers=(("X-Machine-ID", "machine-1"),))
FROM_NGINX = check.Answer(504, "", b"<h1>504 Gateway Time-out</h1>", headers=(("Server", "nginx/1.27.3"),))


class OneBadAnswer(check.Stack):
    """A burst in which nginx answered once by itself, as in the CI run that failed on 2027-01-02."""

    def __init__(self) -> None:
        pass

    def burst(self, client: str, requests: int = 15) -> list:
        return [GOOD] * 30 + [FROM_NGINX]


@pytest.mark.parametrize(
    "fail",
    [
        lambda: check.allowed([GOOD, FROM_NGINX]),
        lambda: check.shared_limit(OneBadAnswer(), "one backend left", {"machine-1"}),
    ],
    ids=["status", "machine"],
)
def test_a_rejected_answer_is_printed_with_status_headers_and_body(fail, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="1 of .* answers rejected"):
        fail()
    printed = capsys.readouterr().out
    assert printed.count("REJECTED") == 1, "only the rejected answer is printed"
    for part in ("status 504", "nginx/1.27.3", "X-Machine-ID: (none)", "504 Gateway Time-out"):
        assert part in printed
