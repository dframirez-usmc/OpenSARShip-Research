# Human-directed development strategy

ChatGPT Web is the design and GitHub implementation partner. GitHub is the authoritative code and aggregate evidence channel. The researcher's workstation runs ordinary reviewed Python commands in the native terminal; Codex is optional for investigation, not a required execution agent.

## One-time workstation setup

1. Keep the existing repository and local dataset, metadata, archives, checkpoints and frozen locks. Close other pipeline writers and notebook kernels. Review Git status, fetch the approved branch, review incoming differences and fast-forward manually. Never reset or clean the workspace indiscriminately.
2. Select the existing OpenSARShip Python environment with VS Code's Python: Select Interpreter. In its native terminal confirm python --version and python -m pip check. The existing editable package must resolve to this checkout's src/opensarship. Only if needed, explicitly run python -m pip install -e . (or your normal requirements installation). No additional Python dependencies are introduced.
3. From the repo root run python tools/validate_release.py --profile unit-tests --dry-run. It shows the exact absolute interpreter, working directory, commit and commands without creating reports or executing a pipeline.
4. Run python tools/validate_release.py --profile unit-tests and approve the displayed plan. Inspect the full terminal and local report.
5. Optional: install official GitHub CLI (Windows: winget install --id GitHub.cli -e), reopen the terminal, then gh auth login --hostname github.com --web and gh auth status --hostname github.com. No GitHub CLI is required for local validation. Use the intended GitHub account, and never print/copy a token into a chat or a repo. For least privilege, use a fine-grained personal access token restricted to this repository with Issues: write and Commit statuses: write (Metadata read is implicit) via GH_TOKEN supplied securely to the publishing terminal; the normal gh login uses its own OAuth credential and may grant broader access. Review credential storage and organization policies. The harness does not install or configure credentials.

Official documentation: https://cli.github.com/manual/gh_auth_login and https://docs.github.com/en/rest/commits/statuses and https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens.

## Routine operation

Run one command from an activated OpenSARShip terminal or choose Tasks: Run Task from the VS Code Command Palette. The checked-in .vscode/tasks.json uses the selected Python interpreter and process tasks, not shell wrappers.

| Profile | Fixed operations |
| --- | --- |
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

Optional --expect-commit FULL_SHA pins the approved revision. Without it the displayed current clean checkout is the revision you approve. The harness does not fetch or execute a newly pushed commit automatically. To synchronize, use your normal Git review, git fetch origin, git diff HEAD origin/release/v0.12.0, then git pull --ff-only only when appropriate.

## Visibility and evidence

Harness status labels use terminal colors automatically (green PASSED, red FAILED, cyan RUNNING, yellow BLOCKED/CANCELLED). Use --color always if terminal detection misses Git Bash, or --color never / NO_COLOR for plain harness output. Colors do not enter structured reports or GitHub comments; raw subprocess logs retain the original child output. Each command is printed in full (shell=False) and executed with the same Python interpreter from the repository root. Child output is streamed immediately to the terminal and saved to a separate raw log, including carriage returns from progress bars. Because the child output is piped rather than attached to a real TTY, some terminal-specific formatting may differ. A silence-only heartbeat indicates elapsed time if no output arrives for 30 seconds; it is not a percentage estimate. Ctrl+C requests cancellation; the runner terminates its direct child if necessary. No promise is made about unrelated child processes started by arbitrary code. Hard power loss can leave a stale RUNNING report or .run_lock; inspect active processes and preserve evidence before manually removing a stale lock.

Reports under reports/validation/<run-id>/:
- validation_report.json: versioned local machine-readable result, command arguments, environment, state, timestamps, exit codes, metrics and digests.
- validation_report.md: human-readable summary with raw log locations and local diagnostics.
- <step>.log: complete merged stdout/stderr for that command, streamed live.
- pytest.xml: structured regression counts when pytest was run.
- Evidence JSON files: collected from verified source/checkpoint/manifest artifacts, including local readiness and leakage tables.
- publication_receipt.json: present after an authorized publication attempt that received a comment URL.
- latest.json (in parent): pointer to latest local report.

PENDING, RUNNING, PASSED, FAILED, BLOCKED and CANCELLED are execution states, not scientific release acceptance. Stop on first failure; do not run later commands. Exit 0 means local success; 1 means failure; 2 means blocked or declined execution; 130 means interrupted; 3 means local success but publication failed. Dirty checkout or mismatched approved commit blocks execution; identity is checked again at completion. Results are tied to the exact checked-out commit and are not cryptographically attested; trusted local code and artifacts are assumed.

## GitHub evidence publication (optional)

Public reporting destination: one issue per major/minor software series from v0.14 onward. v0.14 uses [issue #6](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/6). Historical reports remain in [issue #1](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/1). The tested commit's pyproject.toml determines the series; patch/post versions share the issue. Lookup uses a stable body marker across open and closed issues; duplicates block publication. A missing issue is created only after explicit authorization. Dry-run performs no network requests. Concurrent first-time issue creation is not atomic; pre-create each release issue before parallel validation.

Preview without network:

    python tools/publish_validation.py --dry-run

Publish the latest existing completed report:

    python tools/publish_validation.py

Or execute and publish in one invocation:

    python tools/validate_release.py --profile split-data --verify-reuse --publish

The runner asks for execution approval and then shows the exact sanitized public payload before asking for publication approval. To explicitly authorize both in advance, use --yes --publish after reviewing a dry run and publication policy. There is no automatic publication unless requested. Native task OpenSARShip: Publish latest validation (public GitHub) publishes an existing run, and OpenSARShip: Validate experimental split and publish (public GitHub) combines both. The task OpenSARShip: Validate and publish (select profile, public GitHub) lets you select any profile. The CLI also accepts --report PATH for a specific prior local report.

Publication is restricted to the intended repository and issue. A comment contains the full tested Git SHA, fixed profile/step labels, exit codes, elapsed seconds, numeric/boolean aggregate metrics and selected SHA-256 digests. Then the tool posts the matching per-profile commit status local/opensarship/<profile> with the comment URL. No branch names, arbitrary text, commands, absolute paths, vessel/observation IDs, imagery, source records, raw logs or tracebacks are sent. Preview the payload: even aggregate metadata or hashes can be sensitive, so do not publish if inappropriate. Local reports contain more information and remain ignored by Git. Explicit GitHub tokens are removed from scientific subprocess environments, but this is not a security sandbox and other local credentials may remain accessible. Do not execute untrusted code.

If publication fails, the local report remains valid and can be published again without rerunning the pipeline. If the comment was confirmed but status failed, the local receipt permits retry of the status. A network interruption after the server accepted a comment but before a receipt was written can result in a duplicate on retry. The tool does not modify source branches, merge PRs, or change scientific references.

After publication, return to ChatGPT Web and request review of the latest local validation for the commit or profile. The GitHub connector can retrieve the issue comments and commit statuses. No raw logs need to be copied unless diagnostics require them. Public results do not automatically trigger a new message in this chat.

## Development and acceptance boundaries

No scheduled polling, self-hosted GitHub runner, autonomous fixes or automatic merge. Routine testing no longer depends on the Codex extension. The researcher reviews requirements, code and validation, and authorizes the release. The harness is an execution/evidence layer; it does not change any scientific algorithm, reference, data product version or split policy.

Accepted v0.11.1 enhancement counts and v0.12.0 benchmark population are used as regression gates. A future intentional scientific change must update the explicit expected metrics with researcher approval; do not weaken them to make a failing test pass. Integrity evidence is obtained by exact comparison with the approved reference rather than merely reading historic report files.

## v0.13.0 VQA validation

The split-data profile now also exports versioned TRAIN/TEST inputs. The new vqa profile consumes those inputs; full includes VQA. Use --split-version v2 --allow-new-split on split-data or full to authorize a separate fresh 100-second solve; subsequent runs omit --allow-new-split. See [VQA](visual_question_answering.md). Existing historical v1 remains unchanged. The publisher allowlist includes only aggregate VQA sample counts and product digests, never labels or images.

As of v0.13.5.post4, `unit-tests` and `split-data` are the preferred validation profile names. `unit` and `benchmark` remain input aliases; new reports use canonical names. Legacy reports remain publishable; internal Phase 10 artifact names and step labels are unchanged.


## Developmental and official dataset version policy

A new major release indicates changes to the official golden data. It does not require a major version bump every time a candidate dataset changes during development. Dev/feature branches may evolve and regenerate candidate datasets under minor, patch and post versions, including after the first major release. Only explicitly vetted, approved and tagged major releases promote a draft dataset to official golden status. Existing released tags remain immutable. No persistent dev branch is required during v0 development. Intermediate enhancements are not golden by default. Integrity and lineage hashes of development products are not release fingerprints.

A software version is a development milestone, not a Git commit counter. Multiple preparatory commits may share an unreleased, untested version; after a version is submitted for testing or validated, subsequent code changes normally increment the patch (or minor for new features). Evidence always identifies the full commit SHA.

## v0.15 comprehensive validation

All profiles run pip check, pytest and compilation first. Full is the default profile; use a fresh split version and --allow-new-split to explicitly authorize an independent solve. The MILP limit is 100 seconds for a new split; feasible time-limited solutions still must pass all constraints. It does not limit total workflow duration. The enhancement version groups content-addressed unsplit inputs from current verified enhancements, not a selector for arbitrary prior scientific policies.

    python tools/validate_release.py --profile full --enhancement-version v1 --split-version v5 --allow-new-split --publish --yes

The full run executes setup, integrity evidence, enhancements, unsplit VQA generation and evidence, experimental split and evidence, split VQA generation and evidence. The publisher sends a summary and separate VQA evidence comments under the same run ID, software version, input version and tested commit. Reports do not publish local file paths. --yes skips the two interactive confirmations; omit it to inspect/approve interactively.

## Contributor protocol and validation contract

[CONTRIBUTING.md](../CONTRIBUTING.md) is the durable cross-session protocol. Python runtime checks and the shared allowlisted workflow grammar in tools/validation_profiles.py are authoritative; the redundant JSON schema was removed in v0.15.4.

## Composable validation profiles (v0.15.4)

Every profile performs pip check, pytest and compilation once. Fixed names remain available (including experimental-split, an alias of split-data; VQA is case-insensitive). Ordered combinations of setup, enhancements, VQA and split are also supported. VQA before split in a composite workflow is unsplit; VQA after split is split-derived. Standalone VQA uses the existing named split; standalone vqa-unsplit uses current enhancements. No operation is repeated except one VQA per source mode. Split generation still requires --allow-new-split when no lock exists; existing named locks are reused and verified.

```bash
python tools/validate_release.py --profile enhancements-VQA --enhancement-version v1 --publish --yes
python tools/validate_release.py --profile enhancements-split-VQA --split-version v5 --publish --yes
python tools/validate_release.py --profile enhancements-VQA-split-VQA --enhancement-version v1 --split-version v5 --publish --yes
python tools/validate_release.py --profile VQA --split-version v5 --publish --yes
python tools/validate_release.py --profile experimental-split --split-version v5 --publish --yes
```

Use --dry-run to inspect the exact planned commands. With --publish --yes the terminal prints the destination, concise confirmation and comment URLs, not the full publication tables. The complete sanitized comments are still posted and local reports retained. --show-public-payload restores the tables; interactive approval and standalone publisher --dry-run retain exact payload preview. Composites containing both VQA modes publish separate evidence comments tied to the same run ID. No arbitrary shell execution.

## Current operating policy

See [CONTRIBUTING](../CONTRIBUTING.md) and [current scientific policy](current_scientific_policy.md) for active version/branch, verified baseline, and commands. Historical examples above do not select the current input. Never freeze developmental recovery counts in validation. Source fingerprints and exact membership checks remain strict. Acknowledge new issue results before development.
