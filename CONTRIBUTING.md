# Contributing to ExoSignal

Thank you for contributing to ExoSignal. As a scientific exoplanet research and prioritization system, scientific integrity, label accuracy, and reproducible benchmarks are top priorities.

> [!IMPORTANT]
>
> **Strict Policy on Scientific Data & Benchmark Reports**:
> Files under `backend/data/reference/` and `reports/` require human review and verified astronomical provenance. AI tools and autonomous agents MUST NOT create, edit, fill in, or fabricate data in these directories under any circumstances. All changes require human verification via `.guard-allow`.

---

## Change Guard Architecture

ExoSignal enforces an automated **Change Guard** (`scripts/guard_changes.py`) to safeguard critical scientific data, benchmark outputs, and test suite rigor.

### Protected Paths

Changes to the following paths are strictly guarded and will trigger CI failure unless authorized by a human reviewer:

- `backend/data/reference/` — Archival truth rosters and Cycle target catalogs
- `reports/.mast_cache/` — Raw MAST API query responses (must never be committed)
- `reports/*.csv` — Machine-generated candidate rosters
- `reports/LABEL_REVIEW.md` — Human audit log and provenance decisions
- `reports/CYCLE4_SOURCE.md` — STScI Cycle 4 official source documentation
- `reports/k6_summary.json` — Empirical k6 load test results
- `docs/assets/**` — Verified visual media and screenshots
- Guard configuration & infrastructure files (`.guard.toml`, `.guard-allow`, `scripts/guard_changes.py`, `.github/workflows/guard.yml`, `.pre-commit-config.yaml`, `.agent/PLAN.md`)

### Human Review & `.guard-allow`

1. **No Autonomous AI Edits to Data**: AI agents and automated scripts must never create, edit, or fabricate data files in `backend/data/reference/` or `reports/`.
2. **Authorized Modifications via `.guard-allow`**:
   - To authorize intentional changes to protected paths during human review, create a `.guard-allow` file at the repository root listing the specific paths or glob patterns (one per line).
   - `.guard-allow` **cannot** bypass the guard's own configuration or script files.
   - Always delete `.guard-allow` after your changes are committed.

### Pre-Commit and CI Checks

- **Pre-commit hook**: Runs `python scripts/guard_changes.py --staged` on every commit.
- **Continuous Integration**: GitHub Actions runs `python scripts/guard_changes.py --full --base <base commit>` on pull requests to and pushes to `main` (see `.github/workflows/guard.yml`). A CI result only protects `main` if a GitHub ruleset requires it.
- **Manual Full Verification**:
  ```bash
  python scripts/guard_changes.py --full
  ```

## Python dependencies

- `backend/requirements.in` and `backend/requirements-dev.in` list the top-level packages; edit only these.
- `backend/requirements.txt` and `backend/requirements-dev.txt` are generated from them, with every version pinned and hashed. CI's Linux jobs and the Docker image install them with `pip install --require-hashes`; CI's Windows job installs `requirements-dev-win.txt`.
- Generated on Linux and Python 3.11 by the lock workflow; never compile locally on another platform and commit the result.
- To update: change the `.in` file and push it. Run the **Compile Python lock files** workflow (`gh workflow run lock.yml`), then download its artifacts with `gh run download <run-id>`. Review the diff and commit the generated files.
- On Windows, install `backend/requirements-dev-win.txt` instead: `pip install --require-hashes -r requirements-dev-win.txt`. The Linux files pin uvloop, which does not install on Windows. The same workflow generates the Windows file from the same `.in` files.

## Known local issues

### Vitest fails on Windows with "Vitest failed to find the current suite" or "Cannot read properties of undefined (reading 'config')"

- **Symptom:** `npm test` fails at collection on every test file, including ones you did not touch, then passes later with no code change.
- **Cause:** the shell's working directory has a lowercase drive letter (`c:\...`), as some editors and agent shells start it. Node then loads `vitest` under two spellings of the same path and the test file cannot find the runner's suite. Starting the same command from `C:\...` passes. CI on Linux is unaffected.
- **Workaround:** `cd C:/path/to/repo/frontend` with an uppercase drive letter and re-run. Check with `node -p "process.cwd()"`. `--pool=vmThreads` also passes from a lowercase directory, but it is not the project's pool.

### `scripts/guard_changes.py` crashes on Windows with a UnicodeEncodeError

- Run it with `PYTHONIOENCODING=utf-8` set (for example `PYTHONIOENCODING=utf-8 python scripts/guard_changes.py --full`): on a cp1252 console it fails when printing the "❯" character. The script is protected, so the fix is raised with the maintainers instead of edited here.

### The guard run with no `--base` or `--staged` ignores untracked files

- **Symptom:** `python scripts/guard_changes.py --full` passes locally, then the Change Guard fails in CI on something in a new file (for example a skip marker in a new test file).
- **Cause:** with neither flag the guard reads `git diff --cached` and `git diff`; neither lists untracked files, so a new file is not scanned until it is staged. CI runs `--base` and reads the committed files.
- **Workaround:** run `git status --porcelain` and stage every file that belongs to the change. Then run `guard_changes.py --full --staged`. After committing, and before pushing, run `guard_changes.py --full --base HEAD~1`, which is what CI runs.
