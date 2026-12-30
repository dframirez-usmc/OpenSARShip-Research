# Human-directed development strategy

The workstation runs reviewed Python commands. GitHub holds the code and optional aggregate evidence for publication-capable profiles. The current VTOR rebuild and its local reports require no GitHub credentials.

## One-time workstation setup

1. Keep the existing repository and local dataset, metadata, archives, checkpoints and frozen locks. Close other pipeline writers and notebook kernels. Review Git status, fetch the approved branch, review incoming differences and fast-forward manually. Never reset or clean the workspace indiscriminately.
2. Select the existing OpenSARShip Python environment with VS Code's Python: Select Interpreter. In its native terminal confirm python --version and python -m pip check. The existing editable package must resolve to this checkout's src/opensarship. Only if needed, explicitly run `python -m pip install -r requirements.txt` to include the development, Parquet and notebook dependencies.
3. From the repo root run python tools/validate_release.py --profile unit-tests --dry-run. It shows the exact absolute interpreter, working directory, commit and commands without creating reports or executing a pipeline.
4. Run python tools/validate_release.py --profile unit-tests and approve the displayed plan. Inspect the full terminal and local report.
5. Optional: install official GitHub CLI (Windows: winget install --id GitHub.cli -e), reopen the terminal, then gh auth login --hostname github.com --web and gh auth status --hostname github.com. No GitHub CLI is required for local validation. Use the intended GitHub account, and never print/copy a token into a chat or a repo. For least privilege, use a fine-grained personal access token restricted to this repository with Issues: write and Commit statuses: write (Metadata read is implicit) via GH_TOKEN supplied securely to the publishing terminal; the normal gh login uses its own OAuth credential and may grant broader access. Review credential storage and organization policies. The harness does not install or configure credentials.

Official documentation: https://cli.github.com/manual/gh_auth_login and https://docs.github.com/en/rest/commits/statuses and https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens.

## Optional OSSDD acquisition

For the optional validated v0.21 OSSDD workflow, run `python scripts/setup_ossdd.py --dry-run`, then `python scripts/setup_ossdd.py --prompt-token` (blank for anonymous). After acquisition run `python tools/validate_release.py --profile ossdd --yes`. The profile is offline, never publishes and does not rebuild OpenSARShip. See [OSSDD integration](ossdd_integration.md).

## Routine operation

Run `python tools/validate_release.py` from a clean checkout in the activated environment. The default immediately runs local complete enhanced validation, including the benchmark audit. Use `--dry-run` for the plan and `--no-yes` for interactive confirmation. Every profile starts with software checks. The VS Code tasks expose the current canonical, enhanced, catalog-only and unsplit modes.

| Profile or option | Fixed operations |
| --- | --- |
| `dataset-pipeline` (default, alias `full`) | Five-stage workflow and independent final benchmark audit; no canonical writes by default |
| `--mode canonical` | Verify source and build complete canonical VTOR only |
| `--catalog-only` | Build both catalogs without VQA or split |
| `--skip-split` | Stop after ALL VQA; no partition or independent benchmark audit |
| `unit-tests` | pip check, pytest with JUnit XML, compileall |
| `integrity` | Read-only canonical source and preparation verification |
| `ossdd` | Local-only offline verification and ingestion of the independently acquired official OSSDD ZIP |
| `ossdd-vtor`, `ossdd-association`, `ossdd-geometry`, `ossdd-metadata` | Separate structural, candidate registration, pixel geometry and metadata checks |
| `sentinel1-acquisition` | Local-only offline verification of exact plan, catalogue, archive, SAFE inventory and receipts; never downloads |
| `ossdd-review`, `ossdd-candidates`, `ossdd-final` | Read-only source diagnostics and local research candidate reports; exact parent artifacts required |
| `setup` | Explicit setup / staged recovery; may repair canonical data |
| `enhancements` | Historical enhancement-only diagnostic |
| `vtor-rebuild` | Historical snapshot diagnostic; explicit `--repeat` / `--release` options |
| `vtor-vessel` | Historical vessel evidence diagnostic |

```bash
python tools/validate_release.py --mode enhanced --workers 4 --seed 42 --test-fraction 0.2
python scripts/audit_benchmark.py --receipt "reports/validation/<run-id>/dataset-pipeline.json"
```

Repeat identical parameters to verify warm reuse; compare receipts and preserve every prior lock. Do not import or optimize an old split to make a new v0.20 benchmark. No automatic downloads, package installation, Git changes or source repair occur in the default workflow. Use `--expect-commit` with the full Git SHA to pin the checkout. The runner checks the working tree and commit again at completion; it never fetches incoming changes.

## Visibility and evidence

The runner uses the current interpreter without a shell. Noninteractive plans show step names. Use `--dry-run` for full arguments. VTOR terminal output groups stages, colors status labels, displays progress bars and condenses verbose diagnostics. Override with `--color never` or `--progress never`. A heartbeat reports elapsed time when output is quiet.

Inspect `reports/validation/<run-id>/`. Each run contains a Markdown summary and JSON receipt, plus logs for executed steps and JUnit XML when pytest runs. For a rebuild, metrics, digests and local details are embedded in the final evidence step. Its temporary `.pending` file is internal. Other profiles can also generate separate evidence files. `reports/validation/latest.json` points to the latest run, which may be incomplete or failed.

Ctrl+C requests cancellation of the direct child. After a hard interruption, check for active processes and preserve diagnostic evidence before addressing a stale `.run_lock` or temporary directory.

PENDING, RUNNING, PASSED, FAILED, BLOCKED and CANCELLED are execution states, not scientific release acceptance. Stop on first failure; do not run later commands. Exit 0 means local success; 1 means failure; 2 means blocked or declined execution; 130 means interrupted; 3 means local success but publication failed. Dirty checkout or mismatched approved commit blocks execution; identity is checked again at completion. Results are tied to the exact checked-out commit and are not cryptographically attested; trusted local code and artifacts are assumed.

## GitHub evidence publication (optional)

`--publish` is rejected for `dataset-pipeline` (including the `full` alias), `vtor-vessel` and `vtor-rebuild`. The standalone publisher enforces the same local-only policy. A passing rebuild requires no public status or issue comment.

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

## Retired validation entry points

Legacy `split-data`, `vqa`, `vqa-unsplit` and composed profiles containing them no longer generate the current benchmark. Use the five-stage dataset pipeline or its explicit exact-artifact scripts. `--profile full` is a local alias of the default dataset pipeline, not an archive-backed repair command. See the [scientific baseline](v0.20.3_scientific_baseline.md).
