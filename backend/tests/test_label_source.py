"""The 15-label rule reads the same label file as when app.config held the setting.

Each case starts a fresh interpreter, because conftest.py points this one at the test fixture, and records which file the label
code opens. The expected files are what the code of commit 109292e opened; the same cases were run on that commit.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings
from app.label_source import label_source
from app.ml import ground_truth

BACKEND = Path(__file__).resolve().parents[1]
LIVE = BACKEND / "data" / "reference" / "jwst_transmission_targets.csv"
CSV = "planet_name,program_id,source_url,observation_type,verified\n"
PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import pandas as pd
opened, read = [], pd.read_csv
pd.read_csv = lambda path, *a, **k: (opened.append(str(path)), read(path, *a, **k))[1]
from pathlib import Path
from app.ml import ground_truth
opened.clear()
ground_truth.generate_ground_truth_labels(pd.DataFrame({"planet_name": ["SYN-1 b"]}))
print("OPENED", json.dumps([str(Path(p).resolve()) for p in opened]))
"""


def opened_label_files(cwd: Path, **variables: str) -> list[Path]:
    """The files that label generation reads in a fresh interpreter with these environment variables."""
    hidden = {"JWST_TARGETS_PATH", "BASE_DIR"}
    env = {k: v for k, v in os.environ.items() if k.upper() not in hidden} | {"PYTHONIOENCODING": "utf-8"} | variables
    done = subprocess.run(
        [sys.executable, "-c", PROBE, str(BACKEND)], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8"
    )
    assert done.returncode == 0, done.stderr
    (line,) = [x for x in done.stdout.splitlines() if x.startswith("OPENED ")]
    return [Path(p) for p in json.loads(line.removeprefix("OPENED "))]


@pytest.mark.parametrize("folder", [BACKEND, BACKEND.parent, None], ids=["backend", "repository root", "elsewhere"])
def test_by_default_it_is_the_live_reference_file(tmp_path, folder):
    assert opened_label_files(folder or tmp_path) == [LIVE]
    assert ground_truth.LIVE_REFERENCE == LIVE


def _write(path: Path, text: str = CSV) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path.resolve()


def test_an_environment_variable_and_a_dotenv_file_still_choose_the_file(tmp_path):
    chosen = _write(tmp_path / "chosen.csv")
    assert opened_label_files(tmp_path, JWST_TARGETS_PATH=str(chosen)) == [chosen]
    _write(tmp_path / ".env", "JWST_TARGETS_PATH=chosen.csv\n")
    assert opened_label_files(tmp_path) == [chosen]


def test_a_relative_path_is_looked_up_in_the_same_order(tmp_path):
    """The working directory, then BASE_DIR, then its parent."""
    cwd, base = tmp_path / "cwd", tmp_path / "root" / "base"
    cwd.mkdir()
    places = [_write(folder / "labels.csv") for folder in (cwd, base, base.parent)]
    for expected in places:
        assert opened_label_files(cwd, JWST_TARGETS_PATH="labels.csv", BASE_DIR=str(base)) == [expected]
        expected.unlink()


def test_a_missing_file_gives_no_labels(tmp_path):
    assert opened_label_files(tmp_path, JWST_TARGETS_PATH="missing.csv") == []
    assert opened_label_files(tmp_path, JWST_TARGETS_PATH=str(tmp_path / "missing.csv")) == []


def test_app_config_has_no_say_in_it():
    assert "JWST_TARGETS_PATH" not in Settings.model_fields
    assert not hasattr(Settings, "get_jwst_targets_path")
    assert not hasattr(ground_truth, "settings")
    assert ground_truth.label_source is label_source
