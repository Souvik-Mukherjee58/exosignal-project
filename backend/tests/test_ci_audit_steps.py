"""CI audits every locked dependency for known vulnerabilities on every run.

`pip-audit --require-hashes --disable-pip -r requirements.txt -r requirements-dev.txt` checks the hashed Python locks
without installing anything; `npm audit --audit-level=high` fails the frontend job when package-lock.json resolves a
package with a high or critical advisory. Each runs right after its job installs, so it audits what the job installed.
Policy (CONTRIBUTING.md): fix by upgrading or overriding to the first fixed version; an advisory with no fix goes to
the decision log (docs/adr/) and CI stays red. The only ignore allowed is one the owner decided in an ADR for an
advisory with no fixed version: a single `--ignore-vuln <ID>` listed in AUDIT_EXCEPTIONS, which stops passing on its
expiry date. No other ignore flag may appear in the workflow.
"""

import datetime
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
PIP_AUDIT = "pip-audit --require-hashes --disable-pip -r requirements.txt -r requirements-dev.txt"
NPM_AUDIT = "npm audit --audit-level=high"

# Advisory ID -> (decision record, first day the exception no longer holds). Remove an entry, and its
# `--ignore-vuln` in ci.yml, as soon as a fixed release exists (see the ADR's "Removal" section).
AUDIT_EXCEPTIONS = {
    "GHSA-fhjh-xqqj-cjf5": ("docs/adr/0014-lightgbm-audit-exception.md", datetime.date(2027, 1, 22)),
}
PIP_AUDIT_STEP = " ".join([PIP_AUDIT, *(f"--ignore-vuln {vuln}" for vuln in AUDIT_EXCEPTIONS)])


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
    assert PIP_AUDIT_STEP in runs
    assert runs.index(PIP_AUDIT_STEP) == install + 1


def test_no_other_audit_ignore_flag_appears_in_the_workflow() -> None:
    text = CI.read_text(encoding="utf-8")
    for flag in ("--omit", "--audit-level=critical", "continue-on-error", "--ignore-vuln=", "--skip-editable"):
        assert flag not in text
    assert re.findall(r"--ignore-vuln\s+(\S+)", text) == list(AUDIT_EXCEPTIONS)


def test_every_audit_exception_is_decided_and_unexpired() -> None:
    today = datetime.date.today()
    for vuln, (record, expires) in AUDIT_EXCEPTIONS.items():
        adr = (ROOT / record).read_text(encoding="utf-8")
        assert vuln in adr and expires.isoformat() in adr, f"{record} must name {vuln} and its expiry"
        assert today < expires, (
            f"The audit exception for {vuln} expired on {expires}: remove it (see {record}, 'Removal') "
            "or record a new decision"
        )
