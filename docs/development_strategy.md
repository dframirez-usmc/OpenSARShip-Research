# Human-directed development strategy

The workstation runs reviewed Python commands. GitHub holds the code and optional aggregate evidence for publication-capable profiles. The current VTOR rebuild and its local reports require no GitHub credentials.

## One-time workstation setup

1. Keep the existing repository and local dataset, metadata, archives, checkpoints and frozen locks. Close other pipeline writers and notebook kernels. Review Git status, fetch the approved branch, review incoming differences and fast-forward manually. Never reset or clean the workspace indiscriminately.
2. Select the existing OpenSARShip Python environment with VS Code's Python: Select Interpreter. In its native terminal confirm python --version and python -m pip check. The existing editable package must resolve to this checkout's src/opensarship. Only if needed, explicitly run `python -m pip install -r requirements.txt` to include the development, Parquet and notebook dependencies.
3. From the repo root run python tools/validate_release.py --profile unit-tests --dry-run. It shows the exact absolute interpreter, working directory, commit and commands without creating reports or executing a pipeline.
4. Run python tools/validate_release.py --profile unit-tests and approve the displayed plan. Inspect the full terminal and local report.
5. Optional: install official GitHub CLI (Windows: winget install --id GitHub.cli -e), reopen the terminal, then gh auth login --hostname github.com --web and gh auth status --hostname github.com. No GitHub CLI is required for local validation. Use the intended GitHub account, and never print/copy a token into a chat or a repo. For least privilege, use a fine-grained personal access token restricted to this repository with Issues: write and Commit statuses: write (Metadata read is implicit) via GH_TOKEN supplied securely to the publishing terminal; the normal gh login uses its own OAuth credential and may grant broader access. Review credential storage and organization policies. The harness does not install or configure credentials.

Official documentation: https://cli.github.com/manual/gh_auth_login and https://docs.github.com/en/rest/commits/statuses and https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens.

## Routine operation

Run `python tools/validate_release.py` from a clean checkout in the activated environment. The default runs immediately. Use `--dry-run` to inspect the complete commands or `--no-yes` to confirm interactively. Other profiles ask for approval unless `--yes` is supplied. The VS Code tasks select explicit profiles, including an archive-backed full run. Use the terminal for the default rebuild.

Every profile begins with the same software checks. The table covers the primary workflows. Use `--help` for the profile list.

| Profile | Fixed operations |
| --- | --- |
| `vtor-rebuild` (default) | Offline preparation from the golden dataset, VTOR snapshot and independent source verification. Add `--release` for local [downstream checks](v0.19_vtor_consolidation.md#downstream-release-checks) and `--repeat` for [independent reconstruction](v0.19_vtor_consolidation.md#reproducibility). |
| `vqa-unsplit` | Generate and verify unsplit VQA. Specify `--enhancement-version unsplit_v1` to use the VTOR input version. |
| `vqa` | Generate and verify VQA from an existing split export. |
| unit-tests | pip check, pytest with JUnit XML, compileall |
| integrity | Read-only exact golden source and scientific ETL verification |
| setup | Existing offline setup script, then independent integrity evidence; setup may perform verified staged recovery |
| enhancements | Offline enhancement script, then verified manifests and current record/count reconciliation |
| split-data | Frozen-lock preflight, existing split script, then checkpoint/readiness/leakage evidence |
| full | Unit tests, offline setup and integrity, enhancements, unsplit VQA, split-data, split VQA |

Example:

    python tools/validate_release.py --profile split-data --verify-reuse

The optional --verify-reuse adds a second benchmark execution and verifies identical checkpoint and lock digests. The full profile may modify dataset/ through the existing authorized setup workflow; use integrity, enhancements or split-data when source modifications are not desired. None of these profiles automatically downloads original archives, installs packages or modifies tracked code. Running any reviewed code locally is not a sandbox.

The benchmark preflight inspects the active lock and known historical outputs/prepared and enhancements/outputs/prepared paths, plus an active staged import. If no lock exists, stop; explicitly approve a fresh optimization with --allow-new-split. If locks conflict, specify the approved prior lock using --import-lock PATH. This must agree with any active or staged lock; no automatic replacement. Archived locks outside the known directories must be supplied explicitly. Record the prior membership as a digest of sorted IDs and preserve existing active lock bytes. Never treat newly optimized membership as preservation.

    python tools/validate_release.py --profile split-data --import-lock "PATH_TO_APPROVED_LOCK.json"

Use `--expect-commit` with the full 40-character Git SHA to pin the checkout. The runner checks the working tree and commit again at completion. It never fetches incoming changes.

## Visibility and evidence

The runner uses the current interpreter without a shell. Noninteractive plans show step names. Use `--dry-run` for full arguments. VTOR terminal output groups stages, colors status labels, displays progress bars and condenses verbose diagnostics. Override with `--color never` or `--progress never`. A heartbeat reports elapsed time when output is quiet.

Inspect `reports/validation/<run-id>/`. Each run contains a Markdown summary and JSON receipt, plus logs for executed steps and JUnit XML when pytest runs. For a rebuild, metrics, digests and local details are embedded in the final evidence step. Its temporary `.pending` file is internal. Other profiles can also generate separate evidence files. `reports/validation/latest.json` points to the latest run, which may be incomplete or failed.

Ctrl+C requests cancellation of the direct child. After a hard interruption, check for active processes and preserve diagnostic evidence before addressing a stale `.run_lock` or temporary directory.

PENDING, RUNNING, PASSED, FAILED, BLOCKED and CANCELLED are execution states, not scientific release acceptance. Stop on first failure; do not run later commands. Exit 0 means local success; 1 means failure; 2 means blocked or declined execution; 130 means interrupted; 3 means local success but publication failed. Dirty checkout or mismatched approved commit blocks execution; identity is checked again at completion. Results are tied to the exact checked-out commit and are not cryptographically attested; trusted local code and artifacts are assumed.

## GitHub evidence publication (optional)

`--publish` is rejected for `vtor-vessel` and `vtor-rebuild`. The standalone publisher enforces the same local-only policy. A passing rebuild requires no public status or issue comment.

For eligible profiles, review the destination, tested revision, redistribution rights and sanitized payload. The publisher uses the software release series to select the GitHub issue and posts a commit status. Specify an exact eligible report when retrying. Replace `<run-id>` in the quoted path.

```bash
python tools/publish_validation.py --report "reports/validation/<run-id>/validation_report.json" --dry-run
```

After explicit authorization, remove `--dry-run` to review and confirm publication. Keep `publication_receipt.json` with the report to support retries. With the runner, `--publish --yes` approves execution and publication together. Add `--show-public-payload` to print the full sanitized tables in that mode.

## Development and acceptance boundaries

No scheduled polling, self-hosted GitHub runner, autonomous fixes or automatic merge. Routine testing no longer depends on the Codex extension. The researcher reviews requirements, code and validation, and authorizes the release. The harness is an execution/evidence layer; it does not change any scientific algorithm, reference, data product version or split policy.

The current [validation checklist](validation.md) separates source integrity, scientific reference agreement, repeatability and downstream acceptance. Inspect changed populations and evidence before revising a reference or frozen membership.

## Developmental and official dataset version policy

A new major release indicates changes to the official golden data. It does not require a major version bump every time a candidate dataset changes during development. Dev/feature branches may evolve and regenerate candidate datasets under minor, patch and post versions, including after the first major release. Only explicitly vetted, approved and tagged major releases promote a draft dataset to official golden status. Existing released tags remain immutable. No persistent dev branch is required during v0 development. Intermediate enhancements are not golden by default. Integrity and lineage hashes of development products are not release fingerprints.

A software version is a development milestone, not a Git commit counter. Multiple preparatory commits may share an unreleased, untested version; after a version is submitted for testing or validated, subsequent code changes normally increment the patch (or minor for new features). Evidence always identifies the full commit SHA.

## Composable validation profiles

`--profile full` explicitly selects offline setup, integrity evidence, enhancements, unsplit VQA, split generation or reuse, and split VQA. It can repair source data. It does not include the VTOR snapshot comparison. The standalone `vqa` profile uses split inputs. In an ordered workflow, VQA before the split stage is unsplit and VQA after it is partitioned. The default versions outside local VTOR workflows are `v1` unless specified.

Preview custom sequences before running them. These examples do not run the pipelines.

```bash
python tools/validate_release.py --profile enhancements-VQA --enhancement-version unsplit_v1 --dry-run
python tools/validate_release.py --profile enhancements-split-VQA --split-version v1 --dry-run
```

The shared [profile grammar](../tools/validation_profiles.py) defines valid sequences and aliases. See [CONTRIBUTING](../CONTRIBUTING.md) for the release protocol.
