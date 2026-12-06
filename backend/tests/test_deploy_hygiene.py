"""Production hygiene: no test tools in the runtime image, no cross-origin access by default, benchmark opt-in.

The app reads its settings when it is imported, so the behaviour that depends on them is checked in a fresh
interpreter per configuration, against the real application, instead of by patching module state.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

import pytest

from app.config import Settings

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
BENCHMARK_PATH = "/api/v1/system/latency-benchmark"

PROBE = """
import json, sys
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
out = {"allow_origin": {}}
for origin in sys.argv[1:]:
    response = client.get("/", headers={"Origin": origin})
    out["allow_origin"][origin] = response.headers.get("access-control-allow-origin")
out["benchmark_status"] = client.get("%s?iterations=10").status_code
out["benchmark_in_openapi"] = "%s" in client.get("/openapi.json").json()["paths"]
print(json.dumps(out))
""" % (BENCHMARK_PATH, BENCHMARK_PATH)


def _run_app(env: Dict[str, str], *origins: str, code: str = PROBE) -> subprocess.CompletedProcess:
    child_env = {k: v for k, v in os.environ.items() if k not in ("CORS_ORIGINS", "ENABLE_BENCHMARK_ENDPOINT")}
    child_env.update(env)
    return subprocess.run(
        [sys.executable, "-c", code, *origins],
        cwd=BACKEND,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _probe(env: Dict[str, str], *origins: str) -> dict:
    done = _run_app(env, *origins)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


# --- 1. pytest is a development tool ----------------------------------------------------------------------------


def _requirement_names(path: Path) -> list:
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*([A-Za-z0-9_.\-]+)", line.split("#")[0])
        if match and not line.lstrip().startswith("-"):
            names.append(match.group(1).lower())
    return names


def test_pytest_is_a_development_requirement_only():
    assert "pytest" not in _requirement_names(BACKEND / "requirements.txt")
    assert "pytest" in _requirement_names(BACKEND / "requirements-dev.txt")


def _requirement_entries(path: Path) -> list:
    """One string per requirement: backslash continuations joined, comments and blank lines dropped."""
    entries, current = [], ""
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.split("#")[0].strip()
        continued = text.endswith("\\")
        current = f"{current} {text.rstrip(chr(92)).strip()}".strip()
        if not continued:
            if current:
                entries.append(current)
            current = ""
    if current:
        entries.append(current)
    return entries


PINNED_WITH_HASHES = re.compile(r"[A-Za-z0-9_.\-]+(\[[A-Za-z0-9_,.\-]+\])?==\S+( --hash=sha256:[0-9a-f]{64})+")


def test_runtime_requirements_are_pinned_with_hashes():
    entries = _requirement_entries(BACKEND / "requirements.txt")
    assert entries, "requirements.txt lists no requirements"
    unpinned = [entry for entry in entries if not PINNED_WITH_HASHES.fullmatch(entry)]
    assert unpinned == []


def test_runtime_image_carries_no_test_configuration():
    assert "pytest.ini" not in (BACKEND / "Dockerfile").read_text(encoding="utf-8")


def test_application_code_never_imports_pytest():
    offenders = [
        str(path.relative_to(BACKEND))
        for path in (BACKEND / "app").rglob("*.py")
        if re.search(r"^\s*(import|from)\s+pytest\b", path.read_text(encoding="utf-8"), re.M)
    ]
    assert offenders == []


# --- 2. CORS: no cross-origin access unless an origin is configured ---------------------------------------------


def test_cors_origins_default_to_none(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert Settings(_env_file=None).CORS_ORIGINS == []


def test_docker_image_default_is_no_cross_origin_access():
    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    assert "CORS_ORIGINS='[]'" in dockerfile
    assert '["*"]' not in dockerfile


def test_production_without_cors_origins_sends_no_allow_origin_header():
    result = _probe({"EXOSIGNAL_ENV": "production"}, "https://a.example")
    assert result["allow_origin"] == {"https://a.example": None}


def test_explicit_origin_is_the_only_one_allowed():
    env = {"EXOSIGNAL_ENV": "production", "CORS_ORIGINS": '["https://a.example"]'}
    result = _probe(env, "https://a.example", "https://b.example")
    assert result["allow_origin"] == {"https://a.example": "https://a.example", "https://b.example": None}


@pytest.mark.parametrize("bad", [42, None, {"a": 1}, 1.5, True])
def test_cors_origins_of_an_invalid_type_is_rejected(bad):
    with pytest.raises(ValueError, match="CORS_ORIGINS must be"):
        Settings(_env_file=None, CORS_ORIGINS=bad)


def test_invalid_cors_origins_stops_startup_with_a_clear_message():
    done = _run_app({"CORS_ORIGINS": "42"}, code="import app.main")
    assert done.returncode != 0
    assert "CORS_ORIGINS must be" in done.stderr


# --- 3. The latency benchmark is opt-in --------------------------------------------------------------------------


def test_benchmark_is_off_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_BENCHMARK_ENDPOINT", raising=False)
    assert Settings(_env_file=None).ENABLE_BENCHMARK_ENDPOINT is False


@pytest.mark.parametrize("env", [{}, {"ENABLE_BENCHMARK_ENDPOINT": "false"}])
def test_disabled_benchmark_is_404_and_not_in_openapi(env):
    result = _probe({"EXOSIGNAL_ENV": "production", **env})
    assert result["benchmark_status"] == 404
    assert result["benchmark_in_openapi"] is False


def test_enabled_benchmark_works_and_is_in_openapi():
    result = _probe({"ENABLE_BENCHMARK_ENDPOINT": "true"})
    assert result["benchmark_status"] == 200
    assert result["benchmark_in_openapi"] is True


def test_test_configuration_enables_the_benchmark():
    assert os.environ.get("ENABLE_BENCHMARK_ENDPOINT") == "true"


# --- local dev and compose ---------------------------------------------------------------------------------------


def _env_value(text: str, key: str) -> Optional[str]:
    match = re.search(rf"^{key}=(.*)$", text, re.M)
    return match.group(1).strip() if match else None


def test_local_dev_template_enables_the_benchmark():
    assert _env_value((REPO / ".env.example").read_text(encoding="utf-8"), "ENABLE_BENCHMARK_ENDPOINT") == "true"


def test_compose_lets_the_benchmark_be_switched_on_without_editing_files():
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ENABLE_BENCHMARK_ENDPOINT=${ENABLE_BENCHMARK_ENDPOINT:-false}" in compose
