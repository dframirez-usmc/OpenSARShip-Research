# Current scientific policy and verified development baseline

This guide distinguishes the existing production-label policy from the accepted v0.17 research-candidate policy. Dated sections describe historical experiments; the [v0.17 decision register](v0.17_scientific_decision_register.md) governs the closed geometry feature. See [CONTRIBUTING](../CONTRIBUTING.md), [curation](vqa_curation.md), [reconstruction](observation_reconstruction.md), and [geometry](image_geometry.md). No approved golden release or major tag is implied.

## Current v0.20 scientific baseline

The [v0.20.3 baseline dossier](v0.20.3_scientific_baseline.md) records the accepted developmental v0.20.2 workstation products: 411,953 VQA rows and 8,721 protected groups, with independent row and leakage verification. Canonical evidence is immutable and the enhanced layer applies task-specific omissions; no thresholds or labels are changed by the documentation release. Provisional direction evidence, retained numerical extremes, and shared acquisitions remain limitations. The earlier figures below are historical, not current populations.

## v0.21 OSSDD evidence boundary

The final v0.21.10 workstation receipt passed 704 tests and all local
validation stages. The independently verified OSSDD layer is optional; its
source, candidate graph, native geometry and report products do not change
the v0.20.3 canonical/benchmark baseline. Preserve all original coordinates,
source splits and label provenance. The mask is dependent rasterized RBB
evidence, not independent hull truth; absent annotations are not negatives.
A global RBB translation of (−1, −1) px substantially improves mask agreement,
but its origin and alignment to the SAR imagery remain unverified. Do not
automatically correct labels, promote associations, infer directed heading,
measure meters or generate combined VQA from this finding. See the
[decision register](v0.21_scientific_decision_register.md) and
[final review](ossdd_integration.md#v02110-final-offline-research-review-and-next-releases).

## v0.22 original-source acquisition boundary

The researcher approved development policy D01–D20; D13 and D17–D19
are deferred. v0.22.2 expands original-source acquisition to the canonical
OpenSARShip roster with independent archive-only integrity evidence. v0.22.3 records the reported
65/87 archive completion and enables native OS-vault password storage and
long-session reauthentication without changing scientific artifacts. v0.22.4
adds separate same-take catalogue nominations, verified XML metadata evidence
and provisional native GRD candidate registration; no label transfer or
scientific acceptance from temporal overlap or raw correlation alone.
The researcher authorized this full source-product scope; no unapproved
provider/product substitution. Metadata access and source archive/SAFE
integrity are distinct from registration or scientific acceptance; canonical
source, prior enhancements, annotations and benchmark remain unchanged. See
[v0.22 decisions](v0.22_scientific_decision_register.md).

## v0.23 Enhanced ground-truth direction

The researcher approved D21–D36, deferred D37–D38 and revised D39: high-confidence
same-take correspondence among OSS, OSSDD and the original Sentinel-1 data may
support promotion of existing vessel labels or coordinates to an independent
Enhanced evidence layer after qualifying scientific validation. This is not
canonical replacement or an automatic golden designation. No promotion is
executed in v0.23.0; same-take overlap and candidate raw containment alone are
insufficient. D13, D17, D18 and D19 remain deferred. The immutable v0.20.3
benchmark and v0.22 evidence remain unchanged. See the
[v0.23 decision register](v0.23_scientific_decision_register.md).
On 2026-12-30 the researcher extended D29 operational authorization: planned
scientifically justified v0.23 payload acquisitions not likely to exceed
100 GB (decimal, cumulative acquisition scope) may proceed without another
approval. Exact roster, storage, explicit download command and hard byte budget
remain required; unknown size or a likely transfer above 100 GB requires
separate review/authorization. Deferred D37/D38 and canonical/benchmark
safeguards remain unchanged. The v0.23.1 POEORB workflow is a bounded, separate
archive family; its geometric diagnostics are not accepted corrections.

## v0.23.8 development scope

Independent DEM and coastline acquisition/context is deferred by the user.
The v0.23 priorities remain native registration recovery, supplemental
same-take image correspondence, OCN discovery/environmental evidence and
separate provenance-backed Enhanced ground-truth candidates. A shared
zero-ellipsoid height hypothesis is a controlled diagnostic alternative to
annotation geometry, not an accuracy assertion or coordinate correction.
See [v0.23.8 experiment](v0.23.8_context_geometry_experiment.md).
D37/D38 and earlier deferred safeguards are unchanged; D39 promotion
requires qualifying high-confidence evidence and separate Enhanced storage.

## VTOR verification scope

The [v0.20 architecture](v0.20_canonical_vtor.md) preserves canonical records independently from the enhancement overlay, generates unsplit VQA and partitions it last with leakage-first seeded stratification. Scientific label-policy thresholds are unchanged. The historical [v0.19 rebuild](v0.19_vtor_consolidation.md) verifies the golden source and the seven-layer candidate snapshot. The repeat comparison checks scientific reproducibility in the same environment. It does not adjudicate candidate associations, promote directional labels, establish a split or export VQA. Use the [v0.18 decision register](v0.18_scientific_decision_register.md) for evidence semantics and the [current VQA workflow](visual_question_answering.md#current-workflow) for task generation.

## Historical full-corpus VQA baseline

Software v0.16.4, commit `f8e96329eeb0bd25f24ac31cca8e0b0950f0cc98`, enhancement v4, split v6. [Issue #10](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/10) records unsplit run `20261213T114555Z-8991e677` and comprehensive run `20261213T170054Z-03d030ec`. Both passed 368 tests and all requested pipeline stages. All reports completed locally per researcher. Source: 15,697 observations / 119,485 physical image associations / 87 products. 15,669 retained, 28 omitted (15 unresolved identities + 13 other exclusions). 47 previously flagged observations reinstated across 14 groups; three groups / 15 observations remain quarantined. 30,651 selected VQA images, 521,067 possible image-question pairs, 410,980 emitted (H 12,832; C 4,275; M 16,315). TRAIN 14,457 observations / 28,270 images / 377,465 pairs; TEST 1,212 / 2,381 / 33,515. Zero required leakage violations. Split v6 is historical verified membership, not a golden promotion.

## Effective label policies

- Original canonical files and source fields remain unchanged. Source reference hashes and population/association checks are strict; generated label and completion counts are measured results, not pinned historical assertions.
- Directional labels are provisional. H is preserved unless missing/invalid, geometry/quality/identity is ineligible, or other affirmative evidence warrants exclusion. C is withheld for missing speed or speed below 2.5 knots, H-C circular disagreement above 45 degrees, or C-M disagreement above 45 degrees after alignment. Prefer H as M reference; otherwise use eligible C. M may reverse 180 degrees; retain directed M if axial disagreement to its reference is at most 30 degrees. A native M with no usable reported instrumental reference can be emitted uncorroborated, subject to native crop eligibility; do not flip it based on rejected C. Time offset is diagnostic only. Scalar speed remains a separate measurement. Neither native SLC geographic bearings nor new resampled images are approved by this policy.
- Identity history: preserve original grouping and flags. A single accepted IMO with complete identifiers, disjoint observed MMSI date ranges, no canonical identifier contradiction and consistent positive AIS lengths can be reinstated provisionally. Quarantine unresolved groups; retain source evidence. Never confuse a registration change with established wrong association. Same-vessel grouping remains a split leakage constraint.
- Numerical static reconstruction v0.1.4: accept at least one independent donor data-take outside the recipient's entire take, with existing direct identity/object/physical checks, original donor values only, all eligible values within existing tolerance, equal per-take weighting. Keep donor IDs, values, take count and support tier; single-take labels carry an explicit VQA review flag. Keep year exact, length/width and tonnage tolerances unchanged. Do not transfer dynamic fields or manual SAR measurements. Categorical recovery unchanged.
- VQA uses effective observed/completed labels with provenance; singleton suppression is label-level only. Model input excludes answer metadata, file names, donor IDs and review flags. Compare observed-only and recovered-label evaluation separately; agreement is not independent ground truth.

## Historical v0.16.5 rationale and acceptance

Uploaded v0.16.4 donor sensitivity: one independent take permits 515 additional missing numeric field recoveries across retained observations (55 from reinstated histories); doubling tolerance under the prior two-take policy yields zero. Existing 382 recoveries imply 897 potential recoveries after relaxation. These are field counts, not unique vessels or VQA questions; new full-corpus evidence is required. No geometry changes. The historical plan paired v5 enhancements with a new v7 split because reconstruction and omission manifests changed. It does not prescribe a new split for VTOR verification.

Review current static donor support counts, exact donor and omission accounting, observed versus recovered provenance, unchanged angular and identity policy, partition coverage, exact membership, required leakage constraints and report manifests. Do not force counts to predicted values. Merge only after researcher acceptance. Historical context in the [v0.17 handoff](v017_geometry_handoff.md).


## v0.17.2 interpretation versus golden source

The developmental interpretation is not frozen. Canonical file inventory and width migration remain strict; preparation compares historical scientific counts and fingerprints as review evidence while requiring current audit/compiled associations to reconcile. New ETL uses warn for historical stage counts; existing verified strict ETL may be reused. Validation publishes actual measured counts and separate source/accounting and historical-reference booleans. Enhancement population is reconciled to the current compiled tables; split population to current IDs and configured lock. The historical reference is not replaced. See CONTRIBUTING.md. Final scientific release expectations require researcher approval.

## v0.17.14 — accepted geometry and candidate recovery baseline

The final directional-recovery run passed 446 tests and the full report stage ([Issue #12](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425)). See the [decision register](v0.17_scientific_decision_register.md) for final decisions, counts and limitations. The 0.16 baseline above remains historical evidence for VQA/split execution, not a current v0.17 production benchmark. Ground-plane SLC and native frame-specific H/C/M/M* recovery are accepted **research candidates**; they have not been promoted into production VQA. The v0.17 conditional H-withholding rule supersedes earlier candidate-review proposals only, not the existing production selection policy. Omission of the reviewed oversized multi-target chip is an upstream research exclusion; source bytes remain canonical. Keep 2°/6° direction thresholds, separate position acceptance, no empirical length scaling, no geographic-only donors, one eventual manual orientation task and explicit provenance. No production VQA generation or new split was authorized for v0.17 closure.
