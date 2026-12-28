"""X-Machine-ID names the machine that answered, only when MACHINE_ID is set (docs/design/two-machines.md)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings, settings
from app.main import app


def test_no_header_by_default() -> None:
    with TestClient(app) as client:
        assert "X-Machine-ID" not in client.get("/health").headers


def test_every_kind_of_answer_names_the_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MACHINE_ID", "machine-1")
    monkeypatch.setattr(app.state, "rate_limit_per_minute", 2, raising=False)
    with TestClient(app) as client:
        answers = [client.get(path) for path in ("/health", "/", "/api/v1/planets/No%20Such%20Planet", "/")]
    assert [a.status_code for a in answers] == [200, 200, 404, 429]
    assert [a.headers["X-Machine-ID"] for a in answers] == ["machine-1"] * 4


@pytest.mark.parametrize("value", ["a b", "a\r\nX-Other: 1", "x" * 65, ""])
def test_a_value_that_is_not_a_plain_name_is_refused(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(MACHINE_ID=value)
