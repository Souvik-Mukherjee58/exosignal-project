"""CI audits every locked dependency for known vulnerabilities on every run, with no ignore list.

`pip-audit --require-hashes --disable-pip -r requirements.txt -r requirements-dev.txt` checks the hashed Python locks
without installing anything; `npm audit --audit-level=high` fails the frontend job when package-lock.json resolves a
package with a high or critical advisory. Each runs right after its job installs, so it audits what the job installed.
Policy (CONTRIBUTING.md): fix by upgrading or overriding to the first fixed version; an advisory with no fix goes to
DECISIONS.md and CI stays red. So no ignore flag may appear in the workflow.
"""

from pathlib import Path

import yaml

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
PIP_AUDIT = "pip-audit --require-hashes --disable-pip -r requirements.txt -r requirements-dev.txt"
NPM_AUDIT = "npm audit --audit-level=high"


def _runs(job_name: str) -> list[str]:
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    (job,) = [j for j in jobs.values() if j.get("name") == job_name]
    return [step.get("run", "").strip() for step in job["steps"]]


def test_the_frontend_job_audits_its_locked_dependencies_after_installing_them() -> None:
    runs = _runs("Frontend Lint, Test & Production Build")
    assert NPM_AUDIT in runs
    assert runs.index(NPM_AUDIT) == runs.index("npm ci") + 1


def test_the_backend_job_audits_both_hashed_locks_after_installing_them() -> None:
    runs = _runs("Backend Lint, Type Check & Test Coverage")
    install = next(i for i, run in enumerate(runs) if "-r requirements-dev.txt" in run)
    assert PIP_AUDIT in runs
    assert runs.index(PIP_AUDIT) == install + 1


def test_no_audit_ignore_flag_appears_in_the_workflow() -> None:
    text = CI.read_text(encoding="utf-8")
    for flag in ("--ignore-vuln", "--omit", "--audit-level=critical", "continue-on-error"):
        assert flag not in text
