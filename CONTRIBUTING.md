# Contributing to OpenSARShip-Research

This repository extends the published OpenSARShip datasets into a reproducible research corpus and task-specific machine-learning benchmarks. Scientific correctness, traceable data transformations, and explicit researcher acceptance take precedence over preserving historical developmental implementations. This document records the operating protocol for human contributors and AI-assisted development, including future ChatGPT sessions. Read it before making changes. Detailed commands and technical methods live in [docs/](docs/README.md); see the [development strategy](docs/development_strategy.md) and [validation guide](docs/validation.md).

## 1. Human-directed development loop

1. At the beginning of each development session, inspect GitHub issues and new validation comments, open PRs, main, relevant feature branches and recent commits. The researcher may have committed, merged or changed branches outside the conversation. Do not assume the prior session's head is current.
2. Acknowledge newly received validation evidence on its GitHub issue, identify the tested commit and run, summarize key pass/fail findings, and distinguish receipt from acceptance. Do not repeatedly acknowledge already reviewed reports. This happens during active review, not via background polling.
3. Define the requested feature or correction, inspect the affected source and tests, choose the version and branch, and explicitly identify any scientific or data baseline changes and required downstream regeneration.
4. For new major/minor release series, create a dedicated validation issue with the publisher's stable release-series marker; reuse the issue for patch/post updates. Link the PR to the issue.
5. Implement changes in the appropriate shared library, CLI, notebook, test and documentation layers. Inspect diffs, add regression tests, and run available software checks. Preserve user commits; never silently overwrite unrelated work.
6. Commit and push the proposed revision. Report the branch, software version, exact commit SHA, affected artifacts, tests actually executed, blockers, remaining uncertainties, and copyable local validation commands. Do not claim tests passed unless evidence exists.
7. The researcher runs the reviewed validation plan on their workstation with the full corpus. The tools publish aggregate evidence to the version-specific issue. Review results, diagnose discrepancies, and iterate with patch/post versions as needed.
8. Only after researcher approval and adequate validation, merge the PR. A passing CI suite, successful execution, frozen split or SHA-256 digest is not itself scientific acceptance. Never automatically merge, tag or release from an AI-assisted implementation step.

## 2. Versions and branches

- Software uses vMAJOR.MINOR.PATCH with optional .postN. Update pyproject.toml, src/opensarship/__init__.py and CHANGELOG.md consistently. New functionality increments minor; fixes, small enhancements and documentation updates increment patch (or post for small corrective updates).
- A version is a development milestone, not a commit counter. Multiple preparatory commits may share the same unreleased, untested version. Once a version has been submitted for validation or tested, increment patch/post for subsequent corrections, or minor for new features. Always identify evidence by the full commit SHA.
- New feature branches should normally originate from the latest accepted main. Use descriptive names such as v0.15-unsplit-vqa-and-comprehensive-validation. Minor fixes to an open feature belong on its existing branch.
- A genuinely independent feature may branch directly from main. If it requires unmerged functionality, a temporary stacked branch/PR is appropriate: target the prerequisite branch for review, merge the prerequisite first (prefer ancestry-preserving merge), then retarget the dependent PR to main and review/revalidate its final merge candidate. Do not delete the prerequisite branch before retargeting the dependent PR. Avoid unnecessary stacking and unrelated changes.
- No persistent dev branch is needed during v0 development. Reconsider dev after the first approved major release.
- Each new major/minor series has one GitHub validation issue (e.g. v0.15 - Unsplit VQA and comprehensive validation), with a stable marker of the form <!-- opensarship-validation-series: v0.15 --> in the issue body. Patch and post reports share that issue. Historical pre-v0.14 evidence belongs to the legacy issue.

## 3. Scientific release policy

**A new major release indicates changes to the official golden data.** This is a promotion rule, not a restriction on development. Changes to candidate datasets may occur under minor, patch and post versions on feature/dev branches, including after v1.0.0. A major release promotes a vetted draft baseline to the official release and is associated with a GitHub tag and published verification fingerprints. Previously released tags and official fingerprints remain immutable.

Reserve the term golden for highly vetted, scientifically validated, explicitly approved release data. Generated, software-verified, scientifically reviewed and officially golden are distinct states. During v0 development the complete golden corpus and task products have not been approved; VQA is developmental. Enhancements are intermediate research artifacts, not inherently golden deliverables.

Prioritize correctness, simplicity and reproducibility of an identified revision, not backward/forward compatibility with obsolete developmental products. Changes to enhancement algorithms, schema, label policy or image eligibility may invalidate downstream split/VQA products. Clearly disclose these changes and rebuild the affected baseline when appropriate. Do not silently relax structural checks or change expected reference metrics just to obtain a passing result. Review and explicitly approve intentional scientific baseline changes.

## 4. Directory ownership

| Location | Responsibility |
| --- | --- |
| downloads/ | Original large source archives; preserve bytes and pinned hashes. |
| dataset/ | Canonical repaired/harmonized source corpus; setup is the controlled writer. |
| enhancements/ | Intermediate scientific data, metadata, checkpoints and unsplit VQA inputs. |
| outputs/ | Final developmental or approved task products (experimental split, VQA, future datasets). |
| src/ | Reusable scientific and engineering functionality. |
| scripts/ | User-facing dataset construction/processing CLI entry points. |
| notebooks/ | Corresponding interactive workflows, nearly one-to-one with scripts; share library functionality instead of copying algorithms. |
| reports/ | Analytical review scripts and local diagnostic/validation outputs. Reports are not mandatory for normal dataset construction. |
| tools/ | Development/validation/publication utilities and their contracts; may be omitted from a public distribution if appropriate. |
| tests/ | Unit/regression tests and reviewed reference fixtures/checksums under tests/reference_snapshots/. |
| docs/ | Feature-oriented methodological and operational documentation. |
| archived/ | Preserved historical/recovery material; not an active dataset input. |

Keep dataset-specific repair in setup, observation/image linkage and effective-label omissions in enhancements, and review-only analysis in reports. Do not require split execution for unrelated diagnostics or unsplit VQA. Put shared functions in src; tools can call scripts and reports for validation.

## 5. Scientific and software design invariants

Read [current scientific policy](docs/current_scientific_policy.md) before changing labels, donor recovery, imagery or validation. Historical figures and completion counts are evidence, not automatic gates for an evolving Enhancement.

- Preserve original source archives and traceable canonical repairs. Verify exact relative paths, file bytes, observation/image associations, metadata provenance, and transformation policy. Do not silently discard original source evidence.
- Distinguish physical files, observations, unique/candidate vessel identities, eligible images, partition assignments, emitted samples, and independent ground truth. Document the population and denominator of each count.
- Keep original labels, completed/recovered values, donor evidence, conflict flags and effective omissions distinct. Missing, conflicting or unsupported values are not guessed. Classification rarity is label-level suppression, not automatic observation exclusion. Do not turn an unverified candidate orientation or agreement between sources into verified ground truth.
- Preserve required observation, content and group leakage constraints across TRAIN/TEST. Verify exact membership separately from optimizer status. A time-limited feasible MILP solution may be accepted only if every required constraint passes. The default new solve budget is 100 seconds, not a bound on total workflow time.
- Unsplit VQA uses current verified enhancements, common image/label eligibility, and no TRAIN/TEST assignment. Split VQA uses a separately identified experimental split. Both pathways share the VQA generator and must identify their inputs, policies, counts, provenance and omissions. Compare the unsplit population against the union of split populations when scientifically appropriate.
- Use deterministic ordering, explicit seeds, typed serialization, exact readback/conservation checks, versioned manifests, and content fingerprints. Distinguish local receipt identity (which may include absolute paths, software versions and execution details) from portable logical dataset identity.
- Golden releases require published SHA-256 file fingerprints and portable logical fingerprints suitable for independent reproduction. A relocated file has the same byte hash if its contents are unchanged; location-dependent checkpoint or product identities may change. Do not claim cross-machine reproducibility from local checkpoint/Parquet hashes alone. Portable final split/VQA logical fingerprinting remains an open release requirement.
- Keep destructive cleanup explicit, previewed and confirmed. Never indiscriminately delete raw archives, canonical data, reference fixtures, or approved release artifacts. During v0, developmental enhancements and downstream products may be regenerated; archive prior local evidence of interest. Preserve path-bound historical receipts as original evidence rather than rewriting provenance.
- Reports should identify configuration and inputs, explain what to inspect in figures and tables, and print native absolute output paths on their own lines with surrounding whitespace. Review reports do not themselves change label or eligibility policy.
- Maintain cross-platform Python behavior (Windows, macOS, Linux). Prefer pathlib, explicit arguments, shared APIs and synthetic tests that do not require the full dataset. Avoid unnecessary dependencies, duplicated implementations and compatibility adapters.

## 6. Validation and publication

All validation profiles run software preflight (pip check, pytest and compilation). The default full profile validates setup and canonical integrity, builds enhancements, generates unsplit VQA, builds an independent named split, and generates split-derived VQA. Geometry/angular and other reports can be reviewed separately or together with reports/generate_reports.py --diagnostic all; see [report commands](reports/README.md). Unit tests and CI do not replace full-corpus validation.

Run from the repository root with a clean checkout and the correct editable Python environment. Suggested validation commands include --publish --yes; the researcher may remove --yes to inspect and confirm interactively, or --publish to keep evidence local.

```bash
python -m pip install -e .
python tools/validate_release.py --profile unit-tests --publish --yes
python tools/validate_release.py --profile full --enhancement-version v1 --split-version v5 --allow-new-split --publish --yes
```

The names v1 and v5 are examples; choose input versions appropriate to the current experiment. Use --allow-new-split only when an independent fresh optimization is explicitly intended; omit it when verifying an existing frozen split. Do not rerun destructive cleanup by default. For a deliberate reset, inspect the plan first and obtain explicit confirmation:

```bash
python scripts/destructive_cleanup.py --scope enhancements
python scripts/destructive_cleanup.py --scope enhancements --apply
```

The script requires DELETE confirmation. Preserve any needed prior artifacts before applying. If a validation fails, inspect the local report and logs, acknowledge the evidence, correct the actual cause, and retest the changed revision. Never bypass failed checks simply to complete the pipeline.

Validation evidence is attributed to a run ID, full tested commit, software version, named input(s), profile and individual function/step. Full validation publishes a summary and separate evidence for the unsplit and split VQA calls. The publisher sends only explicitly allowlisted numeric/boolean aggregate metrics and permitted digests; no credentials, local paths, raw source data, raw logs, IDs or private metadata. Use the publication receipt to retry a failed publication without unnecessary recomputation. Review the public payload and rights before authorization.

## 7. Pull request and release acceptance

Before requesting merge, confirm that the PR documents its intent and scientific impact, the exact tested revision is identifiable, applicable CI and local validation pass, any changed reference or baseline is explicitly reviewed, and required documentation and notebook/CLI interfaces agree. Disclose unresolved scientific questions and untested paths. For a documentation or tooling-only patch, explicitly state that no scientific rebuild is required solely by that patch.

Before tagging a major golden release, obtain explicit researcher approval of canonical data, split and task-specific datasets in scope, their scientific methodology, portable and physical fingerprints, reproducibility instructions, applicable source rights, and release metadata. See [dataset publication](docs/dataset_publication.md), [reference snapshot](docs/reference_snapshot.md), and [VQA](docs/visual_question_answering.md). Never infer golden acceptance from GitHub issue status, tests or counts alone.

See [composable validation profiles](docs/development_strategy.md#composable-validation-profiles-v0154) for ordered workflows, mode-specific evidence and compact authorized publication output.

## 8. Geometry and derived imagery development

For the next feature, use [v0.17 handoff](docs/v017_geometry_handoff.md). Distinguish position, metric and directional suitability; never equate conditional agreement with independent calibration. Persist derived rasters and complete source-to-output transform/label lineage under enhancements; preserve native source pixels and enforce source/derived split grouping. Report native and derived cohorts separately. Review high-error visual cases before promotion. The active policy and last verified counts are maintained in [current scientific policy](docs/current_scientific_policy.md).


## v0 developmental scientific accounting (v0.17.2)

Golden means the physical dataset paths/bytes, not the current interpretation. Keep source manifests, exact canonical hashes, artifact/receipt lineage, unique keys, cross-table coverage and required leakage checks strict. During development, compare old scientific counts, association/group/eligibility fingerprints and metadata recovery totals as review evidence, not immutable acceptance gates. New prepared ETL uses warning-level historical count comparisons; previously compatible strict ETL can be reused. Report current counts and digests, plus historical deviations locally; never rewrite the reviewed reference to hide discrepancies. Split evidence reconciles current compiled IDs and the configured frozen lock. Synthetic fixtures retain exact assertions. Explicit reference capture/comparison remains available for final v1.0.0 review. Existing structural ETL and physical filename audits still apply; future intentional reinterpretations that change their contracts require explicit engineering review.
