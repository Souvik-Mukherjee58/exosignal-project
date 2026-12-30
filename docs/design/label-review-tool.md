# Label review tool: what is needed before it may approve a label

Status: **design only, work stopped (2026-12-30).** Owner: Souvik Mukherjee. Builds on
[ADR 0006](../adr/0006-bulk-mast-query-and-ephemeris-matching.md) and [ADR 0007](../adr/0007-human-approval-in-ci.md).

**An approved label cannot pass the Change Guard in CI today without a bypass.** The fix is in guard files, which only the
owner may change. Nothing else in this document has been built. See [Why the work stopped](#why-the-work-stopped).

## Problem

The project needs 15 human-approved labels and has 0. The owner decided on 2026-12-30 to keep the documented rule: a label is
approved only with `scripts/review_labels.py`, and only when the transit of that planet was matched to the JWST observation.
The tool cannot approve anything yet, because the time conversion and the MAST query are missing.

## Why the work stopped

An approval changes two protected files: `reports/LABEL_REVIEW.md` and
`backend/data/reference/jwst_transmission_targets.csv`. The only documented permission is an untracked `.guard-allow` file.

| Where the guard runs                                   | Sees `.guard-allow`? | Result for an approval commit |
| :----------------------------------------------------- | :------------------- | :---------------------------- |
| Local hook (`--staged`)                                | Yes                  | Pass                          |
| CI on the pull request (`--full --base <base commit>`) | No                   | **Fail**                      |
| CI on `main` after the merge (`--full --base HEAD~1`)  | No                   | **Fail**                      |

- `.guard-allow` cannot be committed: it is one of the guard's own files, and the guard always fails when one of those changes.
- The guard has no other permission mechanism. `guard.yml` passes no approval to it.
- Tested on 2026-12-30 in a throwaway clone with dummy approvals: exit code 0 with the file, 1 without it, as in CI.
- ADR 0007 describes this problem. Its solution and the later v3.3 proposal were never applied.

`main` has no branch protection, so GitHub would let the owner merge a red pull request. That is a bypass, so it is not offered
here as a route.

### What has to change, and who must do it

Only the owner can do this. The files are guard files, and agents may not edit them.

| Change                                                                                      | Where                                                     |
| :------------------------------------------------------------------------------------------ | :-------------------------------------------------------- |
| Accept protected data changes in CI after a recorded human approval                         | `scripts/guard_changes.py`, `.github/workflows/guard.yml` |
| Keep every data check active for approved changes (an approval row for each verified label) | `scripts/guard_changes.py`                                |
| Require a pull request and a passing guard on `main`                                        | GitHub settings                                           |
| Give the approval to an account that the coding agent cannot use                            | GitHub settings and the login on this computer            |

Three facts affect the choice:

1. **The agent currently has the owner's GitHub login.** On this computer `gh` has admin rights on the repository. ADR 0007
   says that a pull request label proves nothing if an agent can set it.
2. **The v3.3 proposal refuses self-approval.** The approver may not be the author of the pull request or of a commit. With one
   GitHub account for everything, nobody could approve. Its approver list is empty on purpose.
3. **The guard change itself will fail the guard once,** because it changes guard files. The owner has to accept that one
   failure. Pull request #1 (`guard.yml`, Node 22) was merged with a failed guard in the same way.

| Option                                                                 | For                                           | Against                                                   |
| :--------------------------------------------------------------------- | :-------------------------------------------- | :-------------------------------------------------------- |
| **1. v3.3 with a second person as approver** (recommended)             | Strongest; already written and tested locally | Needs a second person; never run on GitHub                |
| 2. v3.3, with the agent on its own GitHub account without admin rights | No second person needed                       | v3.3 must be changed to let the owner approve own commits |
| 3. The label `human-approved` from ADR 0007                            | Smallest change                               | Worthless while the agent uses the owner's login          |

Option 2 is the fallback if no second person is available.

## What the tool checks today

`review_labels.py` approves a group (planet and program) only if at least one observation row passes every check:

- `match_status` is `transit_in_window` and the uncertainty is known;
- the time system is in `VALIDATED_TIME_SYSTEMS`, which is empty;
- the planet, the observation ID and three archive hashes are present;
- the row equals the one computed again from the cached archive data;
- no earlier rejection exists, and the program is a plain number.

It then asks for a name, a decision and a confirmation. It writes the log first and the CSV second.

## What is missing

|   # | Gap                                                                                                 | Effect today or after the conversion is added                                                                |
| --: | :-------------------------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------------------------------- |
|   1 | No conversion from MAST times to the time system of the ephemerides                                 | Every row is `ambiguous`                                                                                     |
|   2 | The MAST query was never run; there is no candidate file                                            | The tool has nothing to show                                                                                 |
|   3 | **A full phase curve passes.** It contains a transit, and no check looks at the type of observation | With a validated time system, a 38.9-hour WASP-121 b visit gives `transit_in_window` and no blocker (tested) |
|   4 | Only the middle of the transit must be in the window                                                | A visit that covers half a transit can pass                                                                  |
|   5 | Transit times are assumed to be evenly spaced                                                       | Wrong for TRAPPIST-1, where they shift by up to about an hour, and doubtful for TOI-270                      |
|   6 | A corrected program ID adds a second CSV row; the row with the wrong ID stays                       | Two rows for one planet. 9 of the 27 supported candidates have a wrong ID                                    |
|   7 | The cycle is typed by hand                                                                          | A typing error is not noticed                                                                                |
|   8 | GJ 3470 b has no uncertainty for its transit time in the archive table                              | It can never be approved from that source                                                                    |
|   9 | Two tests require that `VALIDATED_TIME_SYSTEMS` is empty                                            | They must change together with the conversion                                                                |

Gap 3 is the most serious. The conversion must not be merged without a check that rejects phase curves.

## Time systems

### MAST: UTC, at the telescope

| Field           | Meaning                  | Time scale                          | Source                                                                                                            |
| :-------------- | :----------------------- | :---------------------------------- | :---------------------------------------------------------------------------------------------------------------- |
| `t_min`         | Start, MJD in days       | UTC, not corrected for light travel | [MAST field list](https://mast.stsci.edu/api/v0/_c_a_o_mfields.html) gives only "MJD"; scale from the FITS header |
| `t_max`         | End, MJD in days         | UTC, not corrected for light travel | same                                                                                                              |
| `t_exptime`     | Exposure time in seconds | a duration                          | MAST field list                                                                                                   |
| `t_obs_release` | Release date             | not used here                       | not checked                                                                                                       |

MAST does not document the time scale. It was read from the headers of three files of program 2734. They state
`TIMESYS = 'UTC'`. For the single-exposure (level 2) file of WASP-96, `t_min` and `t_max` equal the header keywords `EXPSTART`
and `EXPEND` exactly. Three files of one program are a small sample: the implementation must repeat this for every instrument.

**`t_min` of the combined (level 3) rows is not the start of the science exposure.** It is 17.6 minutes (WASP-96 b) and
39.8 minutes (HAT-P-18 b) before `EXPSTART` in the same file. The cause is not known. Windows must therefore be built from the
single-exposure rows.

### Ephemerides: several systems, often incomplete

The NASA Exoplanet Archive names the system in `pl_tranmid_systemref`
([column list](https://exoplanetarchive.ipac.caltech.edu/docs/API_PS_columns.html)). Queried on 2026-12-30:

| Value     | All transiting planets | The 35 candidates | Reference point | Clock          |
| :-------- | ---------------------: | ----------------: | :-------------- | :------------- |
| `BJD-TDB` |                    758 |                17 | barycentre      | TDB            |
| `BJD`     |                  2,488 |                14 | barycentre      | **not stated** |
| `HJD-UTC` |                     24 |                 2 | Sun             | UTC            |
| `BJD-UTC` |                     41 |                 1 | barycentre      | UTC            |
| `JD`      |                  1,380 |                 1 | **not stated**  | **not stated** |
| Other     |                    142 |                 0 | mixed or empty  | mixed or empty |

"Other" is `HJD`, `HJD-TDB`, `BJD-TT` and empty values.

### Size of each effect

| Effect                                              | Size                       | Source                                                           |
| :-------------------------------------------------- | :------------------------- | :--------------------------------------------------------------- |
| Light travel time, Earth to barycentre              | up to about 8.3 minutes    | [Eastman et al. 2010](https://arxiv.org/abs/1005.4415), sec. 2.1 |
| TDB minus UTC since 2017                            | 69.184 s (32.184 s + 37 s) | same, eq. 4; leap seconds from astropy                           |
| Position of JWST instead of the centre of the Earth | a few seconds              | difference between the header and our calculation, below         |

For the two files, UTC plus light travel time plus 69.184 s gives 205.4 s and 350.2 s. The header keyword `BARTDELT` says 208.7 s
and 351.9 s. So the header's barycentric times (`BSTRTIME`, `TDB-BEG`) are BJD in TDB, and they can be used to test our conversion.

## Proposed design (not built)

1. **Convert** the MAST window to BJD-TDB with astropy, which is already a development dependency. Use the target position.
2. **Archive times:** `BJD-TDB` is used as it is, and `BJD-UTC` and `HJD-UTC` are converted. For plain `BJD` the clock is unknown,
   so the window shrinks by 69.184 s on both sides. Plain `JD` is not accepted: use the time system of the cited paper, or the
   row stays `ambiguous`.
3. **Tolerance:** 10 s for the conversion (the largest difference above is 3.3 s, from the position of JWST), plus 3 sigma of the
   ephemeris, plus the 69.184 s where the clock is unknown. The value must be confirmed by the validation.
4. **Coverage:** the whole transit must be inside the exposures, not only its middle.
5. **Type of observation:** a visit that is a phase curve or contains only an eclipse is refused, even if it covers a transit.
   The type comes from the length of the visit and the proposal, and an unclear type is refused.
6. **Shifting transit times:** TRAPPIST-1 needs a published table of predicted times. Without one the row stays `ambiguous`.
7. **Program, mode and cycle** come from MAST and the STScI page. An approval replaces the CSV row that has the wrong ID.
8. **The approval** stays a separate command that needs the name of the reviewer. It refuses everything that is not eligible.

### Validation before a time system is accepted

- Published mid-transit times of at least 3 planets, each with paper and value.
- The barycentric keywords in JWST headers, for every instrument.
- JWST visits whose transit time is given in a paper.
- Unit tests, and a property test for round trip and order in time.

## Failure modes

| Failure                                         | Required behaviour                                                    |
| :---------------------------------------------- | :-------------------------------------------------------------------- |
| Time system unknown or empty                    | `ambiguous`, no approval                                              |
| Program observed a sibling planet               | Refused; every planet of the star is compared, not only the candidate |
| Two planets transit in the same visit           | Shown to the reviewer; not decided by the tool                        |
| Phase curve or eclipse only                     | Refused                                                               |
| MAST unreachable, or the cache was changed      | Stop. Never use partial data                                          |
| Leap second table out of date                   | Stop. astropy reports it                                              |
| The archive changes an ephemeris after approval | `--summary` reports the approval as not confirmed (exists today)      |
| The process stops between log and CSV           | A logged decision without a label, never the reverse (exists today)   |

## Data that must not be written by an agent

`reports/.mast_cache/**` and `reports/*.csv` are protected. The builder refuses any other place except the system temporary folder,
so a trial run needs `TEMP` set to a scratch folder. The real cache is written by the owner:

```bash
python scripts/build_jwst_labels_from_mast.py --force-refresh
```

## Next steps

1. Owner: choose an option above and apply the guard change.
2. Then: build the conversion with its validation, the phase-curve check and the coverage check, in one pull request.
3. Then: run the MAST query and compare the result with the review packet.
4. Owner: approve labels with the tool.
