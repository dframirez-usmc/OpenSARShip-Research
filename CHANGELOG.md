# v0.23.15 — D39 vessel correspondence review workbench

- Record completed scored localization: 979/1,119 units outscored every local control, 139 have incomplete support, one has a competing control. 1,896 extent and 20 affine reviews are not registration rejections. All 17,752 projected rows retained; equivalent anchor translations duplicate 8,876 computational hypotheses.
- Add a deterministic, scene-stratified pilot and optional full review packet with three population figures, native original SAR imagery in both polarizations, raw coordinate-origin/anchor overlays, source patch boundaries, and weakest scored witness/control replay. Mask invalid SLC samples and preserve immutable hashed output and Parquet review queue.
- No acquisition, accepted association, physical measurements, label transfer, canonical or benchmark changes. Reviewer decisions are separate CSV evidence; see [v0.23.15 review guide](docs/v0.23.15_enhanced_review_packet.md).

# v0.23.14 — Canonical motion semantics and vessel-localized D39 evidence

- Correct the v0.23.13 diagnostic rejection: canonical VTOR deliberately has null omission decisions. Preserve them as unevaluated, keep explicit omissions and identity conflicts withheld, publish a new independent v2 motion component, and never infer VQA eligibility.
- Record the confirmed D39 plan (1,119 review units, 9,591 original links); project representative raw annotation footprints into the selected supplemental measurement using both coordinate-origin hypotheses, both prior context translations and both polarizations.
- Add optional original SAFE localized masked image concordance against nonoverlapping displaced controls, retained source and target footprint diagnostics, cross-kind comparison and competing observation overlap review. Group measurement reads and reuse scene checkpoints. No automatic source-label transfer, coordinate repair, physical measurement, or vessel association acceptance.
- See [v0.23.14 validation guide](docs/v0.23.14_vessel_localization.md).

# v0.23.13 — Environmental diagnostics and Enhanced validation readiness

- Record the complete 15,697-observation ERA5/GlobCurrent corpus, 368 cached subsets, 14,763 joint primary vectors, and repeatable zero-download assembly.
- Retry sanitized provider-side failures once after the initial request roster, retaining successes, enforcing the full-plan retry-inclusive cap, and preserving the v1 corpus fingerprint. Never retry verified-artifact or preflight failures automatically.
- Add offline current-subtracted reported AIS motion diagnostics with explicit speed/time/identity gates, wind exposure, and bounded temporal-excursion sensitivity; no vessel-label inference or replacement.
- Deduplicate D39 nomination review units by observation/source/target, retain every nomination ID, and prioritize dual annotation-kind support for localized review, not automatic acceptance.
- Defer expanded third-party environmental modalities to v0.24; preserve all canonical and benchmark artifacts. See [v0.23.13 guide](docs/v0.23.13_release_maturation.md).

# v0.23.12 — Historical environment corpus acquisition and temporal candidates

- Record completed authenticated pilots: 696/696 ERA5 and 672/696 GlobCurrent observations supported within 1h, edition 202611; 24 current-masked observations. Nearby OCN discovery returned no candidates in 57 completed query scopes.
- Add complete-plan preview, resumable bounded download and offline corpus assembly, reusing exact v1 pilot receipts and snapshots. Explicit aggregate cap under 100 GB, per-request preflights, no partial complete corpus.
- Publish independent typed observation/provider vectors with same-cell hourly component interpolation, nearest-within-1h fallback, four-hour-only review and missing states, traceable request components and joint coverage. No vessel inference or benchmark change. See [v0.23.12 guide](docs/v0.23.12_environment_corpus.md).

# v0.23.11 — Historical environmental discovery and native recovery assessment

- Record 90 new provisional exact native SLC rasters (180 band transforms), 527 remaining unresolved, all 32 checkpoints complete and 13,743 immutable review rows retained. No accepted imagery, labels or benchmark changes.
- Inventory nearby OCN with nested +/-1 h and +/-4 h sensing-interval windows across all Sentinel-1 modes/platforms/takes, positive geographic footprint overlap, complete/incomplete evidence and no payload transfer.
- Plan bounded historical ERA5 10 m wind and GlobCurrent zero-depth current requests from canonical observation positions. Add official-client, size-preflighted single-subset pilots, hashed original NetCDF receipts and native vector sampling; no vessel-motion inference. Authenticated availability remains to be validated.
- Use delayed tqdm only for audited non-logging terminal loops; retain structured/redirected and noisy-loop line progress, suppress nested updates. See [v0.23.11 guide](docs/v0.23.11_environment_context.md).

# v0.23.10 — Native common-height plan and checkpoint reopening fixes

- Reopen the versioned canonical VTOR component, not its model wrapper, using both the acquisition-plan and spatial-VTOR fingerprints. Retain strict path ownership, manifest membership, file hashes and relation counts.
- Normalize native recovery relations to their declared Parquet types before computing content fingerprints, avoiding integer/float digest discrepancies during checkpoint reuse.
- Add an integration regression covering canonical component discovery, plan publication, synthetic raw I/Q scoring, warm checkpoint reuse and rejection of mismatched parent lineage, model-wrapper paths and modified canonical relations.
- Record successful v0.23.9 Enhanced context review: 3,673 dual-band groups, 9,587 localized nomination rows and 1,119 distinct observations; four target measurement or offset reviews. These rows are review candidates, not independent vessel counts or accepted labels. Canonical, baseline, thresholds, existing evidence components, and acquisition scope are unchanged.

# v0.23.9 — Native common-height recovery and Enhanced evidence nominations

- Record the completed 26-scene common-height experiment: 7,934/9,209 unique context searches, including 7,773/9,033 SLC searches compared with 1,083 previously; all retained targets agree and no scored boundary peaks remain. Preserve losses and ambiguity; no claim of absolute accuracy.
- Add offline plan and scene-checkpointed raw I/Q recovery for the unresolved native SLC subset only. Keep every original review row and prior high hypothesis; require exact samples, complete alternatives, valid burst support and unchanged native selection policy.
- Add manifest-bound typed Parquet group, band and tri-source evidence nominations. Require exact independent source transforms, unique supported context in both polarizations, matching target measurement/burst and stable raw AABB/RBB containment; retain competing or inconsistent evidence for review. No label or identity acceptance, downloads, benchmark changes or DEM/coastline acquisition. See [v0.23.9 guide](docs/v0.23.9_common_height_recovery.md).

# v0.23.8 — Controlled common-height supplemental context experiment

- Record all 113 outer IPF versions and 439 valid terrain functions; reconstructed 94,290 reported-height knots have 0.085 m median and 2.806 m p95 residual. Same-swath terrain vectors agree across polarizations; differing grid heights reproduce the 28 discrepant grid-pair separations.
- Add exact parent-bound zero-ellipsoid projection using existing range-Doppler knots for both native source and supplemental target, with no extrapolation or mixed fallback. Preserve the full v0.22 search roster and original evidence.
- Add separate scene-checkpointed image-context comparisons using unchanged v0.22 score, search-radius, support and ambiguity criteria. Report gains/losses, target-switch diagnostics, boundary counts and candidate displacement without promotion.
- Defer independent DEM and coastline acquisition/context per user direction. Native registration, supplemental correspondence, OCN availability and separate Enhanced ground-truth layer remain priorities. No downloads or changes to canonical data, review queue or benchmark fingerprints. See [v0.23.8 guide](docs/v0.23.8_context_geometry_experiment.md).

# v0.23.7 — Original terrain-height function and processor lineage reconciliation

- Record the workstation EGM96 and height-attribution evidence: 94,290 knots, 368 centers, median absolute implied-minus-reported numeric height 0.022639 m versus 7.45912 m with EGM96 added. All 28 geographically discrepant grid pairs exhibit polarization-dependent reported heights.
- Add offline, archive-verified outer SAFE IPF identification with separate nested processor history, exact terrainHeightList samples, strict timestamp support, explicit singleton hypotheses and independent reconstruction at reported and interpolated numeric heights.
- Publish independently fingerprinted Parquet relations and paired cross-swath/polarization diagnostics. No terrain truth, registration acceptance, coordinate correction, label promotion, downloads or benchmark changes. See [v0.23.7 guide](docs/v0.23.7_terrain_reconciliation.md).

# v0.23.6 — Height attribution, processing lineage and targeted geoid context

- Record Windows v0.23.5 success and all 94,290 independent knot and 368 targeted center solutions. Relative paired geometry coincides; substantial common-mode offsets remain.
- Add manifest-bound offline fixed-annotation near-side range-equivalent ellipsoidal height, remaining range rate, explicit reported-height/geoid hypotheses, paired height differences and IPF-version strata from hash-verified SAFE manifest members.
- Add bounded, exact PROJ/NGA EGM96 catalogue/grid acquisition with provider SHA-256, receipt and strict geographic grid validation. No broad DEM or imagery acquisition. No corrections, label promotion, registration acceptance or benchmark changes. See [v0.23.6 guide](docs/v0.23.6_height_attribution.md).

# v0.23.5 — Windows artifact-reference path compatibility

- Normalize ordinary and extended-length filesystem paths at the shared VTOR artifact-reference boundary before deriving relative paths or hashing manifests. Preserve relative reference strings and manifest SHA-256; neither resolve links nor relax existing ownership checks. Cover mixed drive-letter and UNC namespaces in both directions, identical namespaces and outside-root rejection. The previously failing native SLC center roundtrip remains unchanged. No science, data, schema or benchmark changes.

# v0.23.4 — Independent range-Doppler geometric refinement

- Record the completed historical family discovery, verified 55-EOF precise orbit roster and full-corpus geometry diagnostics. Twenty-eight IW1 SLC polarization grid pairs differ geographically despite identical timing; no absolute accuracy or preferred polarization claim.
- Add offline stationary right-looking range-Doppler inversion of verified native tie knots and +/-100 m ellipsoidal-height sensitivity; validate numeric closure independently of annotation coordinates. Independently recompute flagged SLC center timing from verified burst-valid samples and range axis, retaining original separation and separate diagnostic candidates.
- Publish independent manifest-bound typed Parquet relations for solutions, paired grids, targeted SLC centers and descriptive context scene/swath strata. No downloads, threshold relaxation, registration acceptance, label promotion, canonical or benchmark changes. See [v0.23.4 guide](docs/v0.23.4_range_doppler.md).

# v0.23.3 — Precise-orbit geometry reopening fix

- Import the existing verified-path directory helper in the orbit geometry reader. Exercise actual retained EOF bytes, receipt hashes, orbit component lineage and trajectory reconstruction in the geometry roundtrip and check that changed payloads are rejected. No prior acquisition, artifact identities or scientific thresholds changed.

# v0.23.2 — Windows family discovery path compatibility

- Normalize the family discovery root to the same extended-length Windows namespace as the verified inventory, before deriving relative lineage paths. Preserve all existing manifest identity, path ownership and hash checks. Add cross-platform Windows drive/UNC regression tests and display ordinary paths in all three v0.23.1 entry points. No scientific or acquisition-scope changes.

# v0.23.1 — Independent orbit acquisition and geometry diagnostics

- Record workstation v0.23.0 catalogue evidence: all 146 orbit queries completed; 57 take queries returned 601 rows, including 156 normalization failures. Reuse verified orbit queries and isolate OCN, ETAD and alternate native-resolution GRD discovery; preserve the original v1 inventory and audit exact sanitized row dispositions, including recognized COG representations.
- Implement exact nominated POEORB acquisition under the researcher's standing 100 GB operational limit, with bounded authenticated transfer, resumable checkpoints, raw EOF/single-member ZIP preservation, local SHA-256 and provider checksum evidence, strict header/UTC/ECEF/OSV checks, independent typed Parquet source coverage and offline revalidation.
- Add matched SLC polarization annotation-grid diagnostics, explicit Earth Fixed embedded orbit comparison, bounded Hermite interpolation and deterministic held-out OSV checks. Add uncorrected zero-ellipsoid range-Doppler residual/sensitivity diagnostics; sea-level height is not assumed ellipsoidal.
- No canonical imagery, labels, registration acceptance, v0.22 artifacts, thresholds or benchmark fingerprints changed. Actual catalogue-family results, orbit payload access and full-corpus geometry require workstation validation. See [v0.23.1 guide](docs/v0.23.1_orbit_and_geometry.md).

# v0.23.0 — Additional Sentinel-1 product inventory and read-only evidence review

- Record approved D21–D36, deferred D37–D38, revised D39: qualified, same-take multi-source Enhanced ground-truth promotion is a future separate evidence stage; no canonical replacement, automatic identity merge, RBB correction, new physical labels or benchmark generation.
- Add exact-parent offline preview, bounded public CDSE catalogue queries for historical precise orbits, OCN, ETAD and alternative GRD, explicit partial/error/ambiguous coverage, dateline-aware polygon support, deduplicated review-only nominations and byte accounting; typed Parquet, sanitized response snapshots and offline deterministic replay. No payload transfer.
- Add independent follow-up of the immutable v0.22 review queue, paired SLC separation lineage and stratified supplemental context score/support diagnostics. No threshold relaxation or scientific acceptance claim.
- Add targeted synthetic tests and local commands; actual historical catalogue coverage and full-corpus review require workstation execution. See [v0.23 guide](docs/v0.23_sentinel1_enrichment.md).

# v0.22.14 — Supplemental image-context evidence and scientific closeout review

**Final closeout (2026-12-30; documentation only).** All 26 supplemental scene checkpoints complete; 9,448 scored priors, 1,240 unique context candidate searches and 462 dual-band consistent groups. Final review is evidence-complete with 13,743 unresolved queue rows preserved. No verified registrations, label transfers or accepted vessel associations; the v0.20.3 baseline is unchanged. See the [final scientific closeout](docs/v0.22.14_scientific_closeout.md) and [v0.23 handoff](docs/v0.23_handoff.md).

- Record workstation completion of all 26 supplemental GRD/SLC products and 136 supplemental measurement metadata geometries; 9,121 of 9,209 band searches have valid geographic priors.
- Add independent offline same-take image-context comparison using hash-verified native and supplemental measurements, common local ground-coordinate sampling and smoothing, bounded translations, conservative valid-burst support, competing peak diagnostics and scene checkpoints. No pixel-equivalence, corrected vessel location, or label promotion.
- Add closeout diagnostics for raw AABB/RBB coordinate-origin sensitivity, shared-source containment, independent polarization discrepancies and unresolved spatial evidence. Preserve all annotations and distinguish numerical/model diagnostics from calibrated accuracy.
- Suppress fast projection per-item progress lines; retain slow scene checkpoint counts. Document the v0.23 auxiliary/OCN/ETAD inventory and future additional-product backlog (no new acquisition in v0.22).

# v0.22.13 — Supplemental metadata and geographic correspondence

- Recover verified SAFE metadata for the separate supplemental GRD/SLC roster, including scope-specific offline evidence and missing-archive reviews. Preserve canonical metadata snapshots unchanged.
- Project exact independent canonical and OSSDD chip-center evidence into linked supplemental measurements with bounded inverse GRD grids and SLC time/valid-burst geometry; retain ambiguous swath/burst priors and explicit unavailable/review states. Publish separate manifest-bound Parquet relations; no pixel match, vessel identity, label transfer or accuracy claim.
- Remove redundant to-do counters, retain processed done/total and terminal states, compact byte-transfer bars, suppress short SAFE audit bars and reject empty component CLI paths with a useful error.
- Document observed spatial coverage, supplemental handling, orbit and ocean-product opportunities, and v0.22 scientific completion gates.

# v0.22.12 — Consolidated spatial VTOR, compact progress and supplemental acquisition

- Workstation v0.22.11: all 20 linked OSSDD scenes complete, 5,158 band searches, 4,500 exact transpose shortcut searches, 2,109/2,579 linked patches with dual-band candidates, 470 review, 12,582 unlinked; 22,972 band overlaps represent 11,486 distinct patch/observation pairs. The previous summary overcounted linked patches due to accessing missing defaultdict keys; correct new reports without invalidating old evidence. Full batch elapsed 51m46s.
- SLC offset recovery: 502/654 rasters had independent priors, 37 new exact raster candidates (74 band transforms), resulting in 4,810/5,427 candidate rasters and 617 unresolved. No calibrated absolute geolocation or accepted registration.
- Replace nested Sentinel-1 progress bars with plain counted scene completion lines, 30 s rate-limited updates for long child loops, suppression of fast subloops and materialization messages, explicit stopped/incomplete counts. Non-Sentinel-1 progress behavior unchanged.
- Add separate manifest-bound spatial VTOR component: verified original product/measurement lineage, canonical raster and OSSDD patch coverage, normalized affine transforms and five geographic points per transform, geographic review and dual-band separation diagnostics, independently reproduced common-source intersections, distinct patch/observation pairs, stable typed graph nodes/edges and Parquet reader. No vessel-identity edge or automatic label promotion.
- Prepare exact high-priority supplemental plan from complete pinned sibling catalogue groups and a spatial VTOR component. Separate supplemental archive folder, explicit authorization and byte cap, per-product CDSE revalidation, resumable archive transfer and full offline SAFE verification; no actual supplemental downloads in development. Supplemental metadata and cross-product label correspondence remain follow-on work.

# v0.22.11 — Resumable OSSDD registration and independent SLC burst-offset recovery

- Researcher-reported full canonical SLC run: 35/35 complete scene checkpoints, 201/201 opened measurement groups, 4,773/5,427 rasters with provisional transforms (4,443 dual-band, 330 single-band); 654 unresolved. 9,213/9,216 band transforms have exact complex pixels. 270 consistent burst offset groups and one consistent swath offset group; 32 geographic point reviews. Reported-SAR-to-grid median 23.28 m, p95 50.66 m; not calibrated accuracy.
- OSSDD coarse pilot: 8/8 independent dual-band patch transform candidates, 16/16 selected bands exact (NCC 1, raw gain 1, intercept 0), all transposed; 24 band-level common-source window overlaps, not vessel associations.
- Add resumable all-linked-scene OSSDD batch, exact-parent checkpoint replay, complete patch/band/hash roster and source failure review, explicit cross-product ambiguity preservation. Adaptive exact transpose-first shortlist with eight-orientation fallback if no single exact qualified match; shortlist scope explicitly recorded per band, no global uniqueness. Full eight-orientation coarse mode remains available.
- Add separate unresolved-only SLC recovery using exact dual-polarization burst evidence (VV/VH or HH/HV), leave-one-observation-out support from at least three distinct other observations within 0.25 pixel, valid burst center and bounded raw-component search. Preserve previous conflicting geographic highs and require exact I/Q and shared geometry for new provisional candidates. Plan-only audit available; existing batch never overwritten.
- No new archive downloads, canonical/RBB/identity/label/VQA changes, or validated registration/accuracy claims. Real-data recovery and full OSSDD batch pending workstation results.

# v0.22.10 — Resumable SLC batch and coarse-to-fine OSSDD registration

- Researcher-reported v0.22.9 SLC pilot: all nine native rasters in scene 3FF3 produce eighteen independent-band complex transforms, 36 exact I/Q component matches (100% exact pixels, normalized raw RMSE 0), 90 geographic candidates, zero coordinate reviews. One IW2 translation of (-19,914, +149) pixels is observed for every reported chip center; not a general SLC coordinate conversion.
- Run all canonical SLC scenes with explicit `--batch` and immutable per-scene checkpoints, verified exact plan/metadata/canonical/search settings, scene raster and measurement coverage, source completeness and hash verification. Reuse completed eligible checkpoints without reopening imagery; failed source groups are retried. Publish a compact manifest-bound index of exact scene component paths, preserving individual evidence tables. `--recompute` bypasses replay. Independent exact dual-band, per-observation swath and burst offset inventories and reported-vs-interpolated geographic and VV/VH separations remain diagnostics, never applied as coordinate corrections or calibrated uncertainty.
- OSSDD v0.22.9 one-anchor pilot: 169 anchors with hits, 203 occurrences, 194 voted origins, maximum vote count one; all eight patches scored, no high candidates (maximum VV 0.092, maximum VH 0.045). Implement scene-wide block-mean NCC localization across eight signed axis orientations, bounded shortlist, full-resolution raw NCC refinement and existing strict affine-radiometric and independent-band agreement thresholds. Preserve coarse scores, aligned-block agreement, native peaks, ambiguity/boundary reviews and exact signed-permutation pixel-center affine, including transposed non-square source extents. No new scientific acceptance or claim of global uniqueness.
- Supplemental acquisitions, label/identity/RBB changes, canonical artifact writes and benchmark generation remain deferred. Workstation full-batch and real-scene pilot validation is required.

# v0.22.9 — Geographic-inverse SLC registration and OSSDD diagnostics

- Workstation v0.22.8: all 201 SLC time grids and 1,855 burst geometry candidates completed without geometry reviews; the SLC pilot scored none of 432 comparisons (400 outside the raster and 32 with no nonconstant source window). The reported center was not a valid local sub-swath coordinate. The eight-patch OSSDD global pilot completed 16 band searches, but three-anchor votes produced no scored proposals.
- Invert the canonical SAR-reported geographic center against the SAFE annotation’s actual range-column/time interpolation, retaining distinct overlapping burst candidates and numerical roundtrip residuals. No AIS substitution, extrapolation, folded-cell inversion, calibrated accuracy claim or automatic coordinate correction. Retain legacy reported-center strategy. Geographic search defaults to ±64 source pixels; strict independent I/Q and polarization scores, valid burst coverage and explicit ambiguity checks remain mandatory.
- Preserve each prior and window comparison with provenance, aggregate component hypotheses without counting duplicate window solutions, and explicitly distinguish no scored hypotheses from ambiguous scores. OSSDD global proposals now accept a diagnostic configurable one-to-three exact-anchor minimum with hit counts, valid voted origins and maximum votes; report bounded raster dtype and sample-value profiles. Full-patch concordance thresholds, proposal caps and independent VV/VH geometry agreement are unchanged.
- Supplemental acquisition and canonical/RBB/identity/label/VQA changes remain deferred. Workstation validation of the new candidates is required.

# v0.22.8 — Original SLC burst-aware geometry and independent I/Q registration

- Researcher-reported v0.22.7 metadata: 87/87 products, 303/303 measurements parsed, 65,184 geolocation knots, 6,370 orbit vectors and 1,855 bursts, zero review knots, 3,402 classified terminal tie points. Centered OSSDD search: 5,158 band searches, 1,217,512,084 coarse hypotheses, 42,135 full-patch scores (all 2,579 linked patches) in 5:44, no high-concordance or dual-band candidates; three capped searches. Median best full scores approximately 0.064 VV and 0.066 VH, maximum 0.651 VV and 0.507 VH. No threshold relaxation or identity claim.
- Implement separate SLC burst geometry: complete sample validity intervals, local burst timing with azimuth overlap, annotation tie-point interpolation in actual azimuth time and range knots rather than concatenated raster lines, no extrapolation. Record valid sample counts, overlap and support; no orbit inversion or calibrated accuracy.
- Implement candidate native SLC registration: safely decode original complex TIFF (including packed signed CINT via explicit decoding), independent scalar I/Q and band hypotheses in each sub-swath, bounded reported-center prior, strict raw-value scores and distinct-component/shared-transform consensus. Preserve invalid/cross-burst/review candidates; no amplitude-only or phase-fitted promotion. Publish separate immutable SLC transform and geographic evidence.
- OSSDD global scan v3 uses lossless 28-bit prefix filtering before the second 28-bit ordering, preserving full 56-bit hits across tiles and explicit caps; record best full-patch score diagnostics. Actual source-scene registration, SLC geometry and pilot results require workstation testing.
- Defer 26 supplemental archives until geolocation registration is perfected. No new downloads, canonical/label changes or scientific acceptance.

# v0.22.7 — SLC terminal tie-point semantics and hierarchical OSSDD source search

- Researcher-reported v0.22.6: 10,220/10,270 native GRD raster transform candidates, 20,101 band transforms and 100,505 geographic point candidates with no coordinate reviews. All 3,402 reviewed SLC grid points were complete terminal rows (21 knots × 162 measurements). All 5,158 OSSDD band searches were limited with zero full-patch scores.
- Metadata v4 distinguishes a structurally consistent SLC terminal burst boundary row at line=height from malformed raster-addressed points. Preserve original coordinates and hashes; publish separate terminal-boundary evidence, without relaxing GRD bounds, allowing raster access at line=height, or implementing SLC interpolation.
- OSSDD registration v2 adds a bounded native-center proposal prior, deterministic sparse source-window screening and independent full-patch positive-affine scores in each band, with explicit scope, caps and diagnostic outcomes. A wider full-scene ordinal option uses two separated orderings (56 bits) and retains usable uncapped anchors. Independent VV/VH geometry agreement is still mandatory; all candidates remain provisional, not global uniqueness or accepted labels.
- The 26 supplemental same-take archives remain deferred until geolocation registration is perfected. No downloads, data rewrites or canonical/VQA/label promotion. Exact historical data evaluation, SLC burst-aware mapping and calibrated geolocation remain pending.

# v0.22.6 — Native GRD geolocation and direct OSSDD common-source registration

- Record workstation v0.22.5 results: 52 scenes, 102/102 source measurement groups, 40,059 scores for 10,269/10,270 native Patch rasters, 20,149 high-concordance hypotheses, 9,881 dual-polarization consistency candidates, zero disagreements reported. One chip in scene 1A44 produced four review rows. These are candidate evidence, not accepted registrations. All 162 SLC measurement reviews concern the geolocation grid; burst-validity issues were not reported.
- Recover metadata v3 with precise point-level coordinate, geographic value, count and duplicate review reasons, including one-past-end coordinates as distinct review evidence; no clipping, validity relaxation, or coordinate-system assumption. Accept prior metadata v1/v2 for downstream replay.
- Add independent manifest-bound native GRD transform and geolocation component: all native channels and their band alternatives must be accounted for, exact integer affine pixel-center transforms, strict shared geometry for a dual-band chip, SAFE grid interior-only bilinear interpolation, spherical diagonal interpolation sensitivity (not calibrated absolute uncertainty), immutable source and registration lineage.
- Add offline direct OSSDD-to-original GRD search using the existing full-name product hypotheses, 11-sample strict ordinal anchor signatures, tiled bounded-memory exhaustive anchor-start scan, all four axis orientations, capped proposals and complete positive-affine radiometric agreement. Require independent VV/VH agreement for provisional geometry. Join only intersecting windows with identical source scene, polarization and measurement SHA-256; retain native-center location in the OSSDD patch as geometric evidence, not a label/identity association. No full-scene download, label, canonical or benchmark writes. Full real-scene search, calibrated geometry and SLC registration require workstation evaluation.

# v0.22.5 — Native channel registration and metadata review diagnostics

- Researcher reported 57/57 complete data takes, 87 canonical source archives represented in metadata recovery, 26 high-priority noncanonical Level-1 candidates (3 GRD, 23 SLC; 177,330,450,169 estimated bytes), and 54 fully parsed products (52 GRD and 2 SLC). The 33 remaining SLC products require review.
- Fix unlabeled numeric native Patch registration: independently test canonical native channels against the applicable SAFE source bands, never assume dual-channel order, retain explicit labels only for single-channel files, and record band/channel hypotheses, source-group failures, attempted comparisons, scored candidates, and status counts. Prevent an unscored or same-channel alternative from yielding dual-polarization agreement. Return nonzero when no hypotheses yield pixel scores.
- Preserve partial annotation evidence independently of companion XML failures and report SLC metadata review reasons without relaxing geometry or burst validation. Accept v1 or v2 metadata evidence for GRD registration; write new immutable v2 outputs. No extra downloads, canonical changes, accepted registrations or label transfers.

# v0.22.4 — Same-take catalogue discovery, SAFE metadata and GRD registration candidates

- Researcher reported apparent completion of the canonical acquisitions; independent full 87-source offline audit remains workstation evidence. Discover standard Level-1 sibling products through public bounded data-take queries, with exact names/UUIDs, temporal overlap, polarization compatibility, catalogue footprints and distinct review statuses. Produce candidate and group Parquet/CSV evidence, no new archive transfers or label inheritance.
- Recover native Level-1 sensor annotation, original member hashes, field-level provenance and units, zero-based geolocation grids, orbit vectors and SLC valid-sample burst bounds directly from audited SAFE ZIPs. Rehash accessed XML; preserve original measurement bytes and receipt lineage. Calibration/noise vector-list evidence only; no calibration LUT evaluation.
- Add bounded translation/axis-flip native GRD Patch correlation and raw residual/ambiguity evidence, independent polarization comparison and temporary per-band verified TIFF materialization, separate Parquet registration component, no accepted registrations or label modifications. Provisional thresholds and actual historical SAFE/registration results need workstation review. D13 and D17–D19 remain deferred.

# v0.22.3 — Persistent local CDSE credentials and long-session renewal

- Record researcher-reported canonical retrieval: 87/87 exact eligible (52 GRD, 35 SLC), 65 verified (52 GRD, 13 SLC; 189,958,205,228 bytes), one authentication failure and 21 deferred SLC products. Exact service rejection cause was not logged in v0.22.2.
- Add password-only `--save-auth` and `--forget-auth` using a native OS credential vault; no plaintext fallback, token/TOTP storage, or credentials in scientific evidence. Verify password grant before saving, preserve explicit environment/prompt options.
- Recover rejected refresh grants using the active session's password credentials; retry transient identity service failures with bounded backoff, require fresh MFA code when applicable, and never switch accounts implicitly for externally supplied tokens. Report sanitized authentication failure, cached archives, deferred status and completion metrics.
- Use the same immutable bulk plan, archive receipts and partial checkpoint semantics. No new imagery transfer performed during development; no scope expansion, scientific registration, association or canonical/VQA changes. Local workstation OS vault setup and resumed real downloads require execution by the researcher.

# v0.22.2 — Bulk native OpenSARShip source-product acquisition

- Researcher reported first-scene original SAFE manifest access (HTTP 200, 21,746 bytes, exact identity confirmed) and explicitly authorized bulk original OpenSARShip v1/v2 scene/product acquisitions. Expand beyond pilot; preserve the exact-source and integrity requirements.
- Add canonical VTOR source-product roster/ancestry, exact-name CDSE UUID discovery with GRD/SLC handling, immutable plans, and archive-first resumable bulk acquisition through the approved CDSE endpoint. GRD first, SLC next; no automatic substitution, no inferred siblings. Continue independent products after a failure or storage/budget deferral.
- Verify original ZIP SHA-256 and SAFE CRC, member hashes and declared checksums in place without extracting a duplicate copy. Persist independent archive inventory/receipts and keep partials, blocked records and review failures; reuse verified pilot products where already present. Status distinguishes cached receipt/size checks from full offline rehash.
- Actual bulk transfer, archive sizes and real SAFE audits remain workstation evidence. No canonical/OSSDD/VTOR scientific associations, labels, registration or VQA changes. Later full metadata recovery and registration stages are reordered to prioritize acquisition.

# v0.22.1 — Bounded original SAFE metadata access probe

- Record researcher-reported workstation preflight: verified scene plan, 3/3 eligible catalogue products (5,158,836,600 estimated bytes; 776 candidate patch links), 281,187,135,488 bytes free on the shared volume, successful CDSE service token issuance. This is not evidence of actual imagery access or completed acquisition.
- Add explicit `--probe-access` for the exact original `manifest.safe` node only, with a strict 2 MiB application-level metadata cap per selected product, fresh catalogue identity gate, separate metadata receipt/hash and identity consistency diagnostics. No measurement or full product transfer occurs. Reuse the packaging identity checks without weakening extracted SAFE validation.
- Prevent Requests' implicit redirect-body consumption for bounded CDSE operations. Document general-user access and the possible NASA ASF fallback, without implementing provider substitution or changing D01.
- Separate researcher authorization and workstation verification remain required for large imagery transfer; no canonical, VTOR, scientific label or benchmark change.

# v0.22.0.post1 — Windows long-path validation repair

- Correct synthetic Sentinel-1 test filesystem access: restore the extended-length Windows namespace for displayed receipt and SAFE paths, failed-extraction checks and abandoned-partial enumeration/readback. Assert that the verified asset exists before deliberate corruption.
- Workstation v0.22.0: 754/756 tests passed; the two failures occurred during test-side reopening of long paths after successful synthetic acquisition. Production acquisition, offline replay, receipt formats, source data and scientific policies are unchanged. No imagery transfer authorized.

# v0.22.0 — Sentinel-1 original scene acquisition infrastructure

- Record researcher-approved D01–D20 dispositions (D13, D17–D19 deferred).
- Add manifest-bound exact three-scene pilot selection, public CDSE catalogue revalidation, explicitly authorized bounded streaming, secure local authentication/refresh, verified checkpoint and conservative range resume, preserved restart stages, SAFE ZIP extraction and SHA-256/manifest asset checks.
- Add independent content-addressed acquisition and SAFE evidence, offline verification, CLI, notebook, optional dependencies and local-only validation profile with synthetic regression tests.
- No actual scene retrieval, scientific metadata recovery beyond packaging evidence, registration, association, canonical source or benchmark change. Full workstation acquisition and review pending separate download authorization.

# v0.21.10.post1 — OSSDD documentation closeout

- Record successful workstation v0.21.10 validation (704 tests, all stages), the signed (−1, −1) px offset finding, pooled IoU 0.734024 → 0.921813, context evidence and the 20-product, 35.00 GB CDSE plan.
- Reconcile current status, decision register, validation guidance and scientific policy; document v0.22 handoff. Maintainer authorized merging the completed feature. Preserve tested commit and receipt identity.
- Documentation and version metadata only; no algorithm, source, canonical, enhanced, VQA, split or report artifact change. No source imagery downloaded and no scientific labels or associations promoted.

# v0.21.10 — OSSDD final offline research diagnostics

- Acknowledge v0.21.9 workstation validation (690 tests; 15,161 binary masks, 92 overlapping-multiple-RBB components, 73 fragmented RBBs, 1,678 boundary-only mask components, 32 other mask-only components, 5,125 dimension and 4,885 axis candidates). The mask is dependent RBB evidence; no unique-vessel association or metric labels.
- Recompute exact prior candidate relations against source-mask hashes and audit nine global signed integer offsets with clipped padded rasterization, zero-offset conservation, per-patch IoU and split-stratified pooled, median and paired-delta statistics. Retain signed centroid differences for one-to-one positive overlaps, separately report the high-concordance subset. No automatic correction or per-target offset fitting.
- Add native RBB context evidence: merged/fragmented overlap, boundary contact, nearest annotated center, original eligibility and null canonical association; no inferred missing vessels or calibrated confidence. Add offline exact-name CDSE product planning with UUID, snapshot availability, reported size and candidate-patch counts. No downloads, credentials, guessed sibling products or label promotion.
- Add content-addressed final report (four typed relations, two planning/diagnostic CSVs, summary, Markdown), local-only `ossdd-final` validation profile, CLI and companion notebook. Document follow-on scene acquisition, registration, certainty calibration and separate benchmark work. At submission, release merge was contingent on workstation validation and maintainer approval; see the post1 closeout.

# v0.21.9 — OSSDD rotated-mask concordance and research-only VQA candidates

- Acknowledge the successful v0.21.8 workstation run (678 tests; 48,698 unflagged unique envelope pairs, median IoU 0.9231, median center residual 0 px; 4,736 flagged, 1,251 patch count disagreements, four shared UID prefixes and zero cross-split exact SAR byte groups). No accepted observation correspondence or calibrated measurements.
- Audit every native mask against a clipped integer-pixel-center RBB union, using explicit binary-value validation, 8-connected components, overlap links, merged/fragmented/mask-only evidence, component area, centroid, pixel extents and conditional undirected moment geometry. Official OSSDD masks encode RBBs; no independent hull measurements. Separate mask-only validation/test boundary components compatible with the paper's RBB removal policy from other unresolved mask-only components.
- Publish a separate local candidate inventory in reports only: RBB major/minor pixel extent and modulo-180 image axis proposals for unique unflagged box pairs with unique mask concordance; block flagged, unresolved, cross-split UID-prefix and exact-SAR-byte-overlap cases. Preserve source split as provenance, no new split, cross-corpus leakage unresolved, zero accepted labels or benchmark rows.
- Add `reports/review_ossdd_candidates.py`, matching notebook, local-only `ossdd-candidates` profile, exact-parent logical review replay and per-mask byte validation. Add readable grouped OSSDD summaries, explicit `--json` compatibility, consistent console paths, Git Bash color/progress and plain durable logs.

# v0.21.8 — OSSDD quantitative agreement and diagnostic review

- Record the successful v0.21.7 workstation validation (671 tests) and exact-name CDSE lookup (20/20 local hypotheses returned consistent catalogue records; no verified patch registration or new metric calibration).
- Add exact-parent, read-only OSSDD review: all positive same-patch AABB/RBB envelope overlaps, mutual unique-best candidate agreement, ambiguity and source-index discrepancy accounting; split-stratified geometry distributions and coverage with explicit denominators.
- Audit cross-split product UID-prefix overlap and identical SAR/mask bytes separately; retain source warnings and distinguish unsearched detections. Render deterministic native VV/VH and mask diagnostic overlays with verified source lineage, and aggregate plots.
- Add content-addressed local analytical report with typed Parquet, aggregate CSV, JSON, Markdown and PNG, notebook and local-only `ossdd-review` validation. No canonical, VQA, split or physical-label changes.

# v0.21.7 — OSSDD satellite metadata and header transform evidence

- Acknowledge workstation v0.21.6: 658 tests passed; 53,442 RBBs with side candidates, 48,704 unflagged, 43,161 unflagged axial candidates. Registered 0 patches despite 22,696 indexed channel-template entries; do not infer source identity.
- Inventory all source TIFF header tags and supported GeoTIFF affine candidates with explicit CRS, pixel-center convention, tiepoint/matrix, invertibility, corner and paired-band checks. Distinguish non-georeferencing metadata, unavailable/unsupported transforms and mask-only evidence. No source-grid or geolocation accuracy is established.
- Build full-name Sentinel-1 hypotheses from local canonical product names and explicitly labelled source metadata; retain ambiguity. Inventory existing canonical sensor fields, optionally query the public CDSE exact-name catalogue without imagery or credentials, and store immutable offline-replayable metadata snapshots. Separate missing-field candidates, agreement, conflicts, and unavailable metadata.
- Add `scripts/recover_ossdd_metadata.py`, matching notebook, five typed metadata relations and local-only `ossdd-metadata` validation profile. Exact source products, native windows, independent metric geometry and label promotion remain unverified.

# v0.21.6 — OSSDD independent annotation geometry and native channel registration

- Measure all AABB coordinate extents and valid RBB major/minor sides, area, aspect and modulo-180 image axial orientation independently of registration. Retain all source detections, geometry warnings, ambiguous axes and invalid quadrilateral diagnostics.
- Record explicit conditional rounding sensitivity, not a confidence interval. No assumed metric spacing, verified physical dimensions, direction or vessel label promotion; an explicit optional nominal square spacing is separate from verified metrics.
- Correct native GRD template screening for unlabeled numerical Patch/Patch_Cal TIFFs and supported two-channel layouts without assuming polarization order. Preserve channel-level provenance in association v2, read legacy v1, distinguish unsearched from unmatched, and report screening diagnostics.
- Add `scripts/measure_ossdd.py`, companion notebook, immutable geometry catalog and local-only `ossdd-geometry` validation profile (optional combined association pilot). Source, canonical and VQA/benchmark outputs are unchanged.
- Acknowledge the v0.21.5.post2 workstation pass (644 tests, zero registrations); real geometry coverage and registration pilot review remain pending.

# v0.21.5.post2 — Canonical versioned artifact layout

- Use the canonical writer's declared version directory in the association artifact-family guard, retaining Windows path normalization and direct-child, containment and reparse-point validation.
- Replace mocked canonical catalog/model artifacts in the TIFF registration regression with genuine canonical/model writers, Parquet schemas, manifests and verified readers over synthetic source inputs. Exercise real native, ordinary and relative path forms, byte-hash rejection, replay and manifest immutability.
- Addresses the v0.21.5.post1 workstation failure after all 644 tests passed: production canonical artifacts reside under `enhancements/vtor/canonical/canonical_v1/<identity>`, not directly under `canonical/`.
- No canonical, structural OSSDD or source artifact regeneration, registration algorithm or scientific-policy change. Only the new association generator identity changes.

# v0.21.5.post1 — Windows association path normalization

- Normalize the canonical model component path at the association boundary before hashing relative manifest references, including ordinary, extended-length and workspace-relative paths. Maintain containment and reparse-point checks.
- Add end-to-end replay regression coverage for all three path forms. Addresses the Windows `test_build_actual_tiffs_and_replay` failure from v0.21.5 (641 passed, 1 failed; real association step not reached).
- Preserve the verified OSSDD structural component and canonical model identities; no registration-policy or scientific-label change. Association artifacts use the updated generator identity.

# v0.21.5 — Native GRD registration and OSSDD spatial association candidates

- Introduce deterministic prefix/split pilot and full offline search against an exact verified canonical or enhanced VTOR model and an exact structural OSSDD component.
- Use four-hex filename prefixes only as hypotheses for Sentinel-1 product UID blocking; verify native same-polarization numerical GRD chip bytes and patch bytes, then require ordinal anchor agreement and high full-chip positive affine concordance for integer translations.
- Record independent AABB/RBB candidate links through coherent XML crop-center hypotheses, preserve ambiguous, flagged, unmatched and unevaluated instances, and group repeat detections of an observation across patches without asserting new vessel identities.
- Publish content-addressed candidate relations, aggregate receipt and optional in-memory candidate graph. Re-running independently repeats pixel evidence; no changes to canonical, source, structural component, AIS/MT dimensions, VQA or splits.
- Add `scripts/register_ossdd.py`, notebook and local-only `ossdd-association` validation profile. Real workstation pilot and overlay review are required before scientific acceptance; no metric geometry or accepted associations in this version.

# v0.21.4 — Independently verified OSSDD VTOR structural component

- Accept the v0.21.3 workstation standalone-ingestion result: 75,807 source files, 15,161 patches, 45,483 rasters, 55,120 AABB and 53,442 RBB annotations; six count-warning patches retained without fabricated rows.
- Bind the exact pinned standalone source catalog and extracted inventory to a separately immutable VTOR component. Preserve native relations by reference, add source-release and unresolved patch-context relations, and publish namespaced structural graph nodes/edges. Independently replay the graph, verify keys and foreign-key coverage, exact counts, attribute evidence and hashes; verified source asset access checks individual bytes.
- Optionally compose the OSSDD component with an explicit existing canonical/enhanced VTOR model through a pointer-only attachment, with `ossdd.*` query namespace and disjoint graph. Preserve existing model/catalog generators, fingerprints and downstream outputs. No spatial association, physical measurements, product registration or new vessel nodes.
- Add `scripts/build_ossdd_vtor.py`, an interactive notebook and local-only `ossdd-vtor` validation profile. Existing verified source can be reused without an archive or extraction hash scan; optional `--verify-source` performs both scans. Full workstation component verification remains required.

# v0.21.3 — OSSDD source annotation count discrepancy accounting

- Recognize the verified source pattern: a nonempty one-based annotation file missing exactly one index within its declared count. Retain all valid source rows, original indices and declared count, without manufacturing a missing annotation or editing the ZIP/extracted source. Other count discrepancies, malformed rows, duplicate indices and nonfinite coordinates remain fatal.
- Report `PASSED_WITH_WARNINGS` (exit 0) for this pattern when no hard failures occur; report all warning totals, declared/parsed rows and bounded missing-index examples. Catalog v2 records declared/parsed counts, count agreement and the absent declared index in `annotation_files`; affected patch records are flagged incomplete.
- Workstation v0.21.2 preflight examined 30,322 annotation files and reported 12 count mismatches (six AABB/RBB patch pairs). All 12 supplied files independently passed corrected parsing and local fixture ingestion using synthetic rasters; preserve 87 AABB and 87 RBB actual rows, versus 93 declared for each kind. Full pinned catalog validation still pending; no canonical or benchmark changes.

# v0.21.2 — OSSDD native annotation parsing correction

- Match confirmed native AABB coordinate-only rows and RBB rows with explicit centers. Accept exactly the coordinate fields, optionally followed by a complete center pair; preserve absent centers as null and preserve raw source lines, original coordinates and separate annotation namespaces.
- Remain strict about malformed declarations, partial centers, nonfinite coordinates and duplicate indices. Count rows without source centers by kind in the catalog summary.
- Add read-only `--check-annotations` to check annotation members in the downloaded ZIP without network, re-extraction, full archive hashing or catalog writes. Continue checking other files and report bounded examples on failures.
- Verified against the workstation's supplied first failing AABB sample (8 objects) and matching RBB sample (6 objects). Resume with `--offline` to reuse the existing archive and verified extraction. Full-catalog workstation acceptance remains pending; no source bytes, scientific decisions or canonical/benchmark products changed.

# v0.21.1 — OSSDD acquisition/authentication correction

- Verify supplied credentials against Hugging Face's account endpoint and separately preflight the pinned archive metadata before a transfer. Add `--check-auth` for an explicit authentication/access-only check.
- Pass conventional absolute paths to the Hub client on Windows, preserving extended paths for local extraction; expose sanitized HTTP status, filesystem and network diagnostics instead of unconditionally hiding useful errors.
- Permit a failed optional README transfer after successful archive access preflight without changing or bypassing archive integrity verification. Invalid authentication still stops acquisition.
- This patch supersedes the tested v0.21.0 acquisition implementation; planned product/structural integration moves to the next milestone. No scientific policy or source fingerprint changes.

# v0.21.0 — OSSDD acquisition and ingestion

- Pin the official OSSDD ZIP revision and publisher SHA-256; support explicit download approval, a secure optional Hugging Face token, anonymous access and offline reuse.
- Stage and verify safe extraction in an independent OSSDD source directory; inventory all source files, preserve native annotations and inspect TIFF headers without assuming a verified georeference.
- Publish typed, content-addressed OSSDD Parquet catalogs and coverage summaries; preserve AABB/RBB annotation records separately.
- Add standalone setup CLI/notebook, optional Hub dependencies and a local-only offline validation profile. No canonical OpenSARShip, enhanced VTOR, VQA or split policy changes.
- Record the approved v0.21 decision register and phased acceptance design; product association and physical measurements remain future milestones.

# v0.20.3 — Documentation Consolidation and Scientific Baseline Finalization

- Record the complete v0.20.2 workstation validation, independent audit, exact stable fingerprints, task distributions, provenance, omission accounting, numerical review priorities and verified Cargo Barge grouping in the [scientific baseline dossier](docs/v0.20.3_scientific_baseline.md).
- Consolidate workflow, validation, reporting, research and publication guidance around the canonical/enhanced VTOR model, ALL-first VQA and leakage-first final split. Clearly mark historical profiles and golden promotion limitations.
- Align VS Code validation tasks with supported current local modes; remove retired split and VQA profile shortcuts. No scientific algorithms, artifact schema versions, source bytes, identities or benchmark membership are changed.

# v0.20.2 — Independent Benchmark Audit and Scientific Characterization

- Add a read-only benchmark audit after complete enhanced validation; independently reconstruct leakage components, inspect exact class coverage and compare all serialized TRAIN/TEST VQA rows to ALL in bounded batches.
- Generate quantitative/circular summaries, categorical support, provenance, acquisition overlap, editable SVG and 300-DPI figures, and hash-bound local reproducibility receipts. Add an explicit Cargo Barge graph diagnostic with source and pair-review evidence.
- Support fast independent audit of existing exact pipeline receipts without scientific rebuild, and optional prior receipt fingerprint comparison. Preserve v0.20.1 generator identities and existing artifacts.
- Fix terminal detection for the new dataset pipeline, enable live tqdm rendering and status colors, normalize display paths and suppress redundant blank lines.
- Document the repeated v0.20.1 workstation baseline and new validation instructions in [the benchmark audit guide](docs/v0.20.2_benchmark_audit.md).

# v0.20.1 — Windows VTOR catalog path compatibility

- Normalize ordinary and extended-length Windows path namespaces after filesystem resolution before canonical/model containment checks; retain extended paths for artifact I/O.
- Cover local-drive and UNC paths, ordinary/extended catalog reopening, and rejection of sibling, external and escaping link targets. No changes to scientific policy, canonical source bytes or split allocation.

# v0.20.0 — Canonical VTOR and Stratified VQA Benchmark

- Establish the five-stage workflow: canonical source verification, canonical ETL into VTOR, scientific enhancements, unsplit VQA, and group-stratified experimental split.
- Publish a content-addressed canonical VTOR catalog including every source file, raw XML bytes, native rasters, observations, original source evidence and graph relationships. Canonical omission/eligibility is unevaluated; enhanced decisions are separate.
- Add canonical/enhanced model manifests, verification, explicit model readers, new CLI and notebook interfaces, and local validation receipts.
- Replace fresh MILP benchmark selection with a deterministic seeded randomized multilabel group allocation; protect source identity/content and emitted image/donor links. Preserve all existing VQA sample rows and report achieved class coverage and partition size.
- Preserve old scientific references and historical research outputs; full-corpus workstation validation and formal golden-catalog approval remain required.

# v0.19.14 — Finalization and release preparation

- Record the [v0.19.13 workstation baseline](docs/v0.19_scientific_decision_register.md#verified-unsplit-baseline) and warm reuse results. Frozen benchmark validation remains outstanding.
- Report missing frozen splits as skipped. Distinguish membership checks from partitioned VQA in the local receipt and Markdown summary.
- Show scientific coverage and the longest stage before detailed performance counters.
- Remove the obsolete migration fallback from independent preparation. Reproduction requires verified source fingerprints.

# v0.19.13 — Native VTOR access and release checks

- Open verified rebuilds with `Catalog.from_rebuild()` and [Explore_VTOR.ipynb](notebooks/Explore_VTOR.ipynb). Export unsplit VQA directly with `python scripts/create_vqa_samples.py --vtor`.
- Use ordered, bounded workers for ETL file audits, image decoding, SLC transforms, crops and verification. Record throughput and peak process memory where available. Expect new prepared and imagery products on upgrade.
- Retire the migration audit, build, parity, consumer and replay profiles and their run-ID arguments. Replace `Catalog.from_parity` with `Catalog.from_rebuild` using a current rebuild report.
- Add [local release checks](docs/v0.19_vtor_consolidation.md#downstream-release-checks) for snapshot readers, raster ancestry, the induced graph, unsplit VQA and available frozen benchmark products.

# v0.19.12.post1 — VTOR documentation

- Align setup, validation, publication and downstream examples with the local rebuild defaults.
- Document all 79 relations, loading a snapshot from a passing rebuild report and interpreting independent reconstruction results.
- Clarify the separate migration notebook requirements. No runtime, data, schema or scientific policy changes.

# v0.19.12 — Runtime optimization and reproducibility

- Default to the local offline VTOR rebuild. Run `python tools/validate_release.py` in the existing environment.
- Verify each reused imagery product once. Compare graph replay in bounded Arrow batches and read only the columns needed for topology.
- Add [independent reconstruction](docs/v0.19_vtor_consolidation.md#reproducibility) with `--repeat`, including fresh ETL, imagery, masks and decoded scientific relations.

# v0.19.11 — One-command VTOR rebuild

- Add local [vtor-rebuild](docs/v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset) for offline preparation, snapshot construction and independent integrity verification.
- Share verified source inputs within a build. Keep detailed diagnostics in plain logs and summarize long dictionaries in the terminal.
- Retire the migration-specific inventory, rehearsal, deletion and post-cleanup commands. Existing data remains untouched.

# v0.19.10 — Controlled retirement of historical imagery

- Add a [preview-first command](docs/v0.19_vtor_consolidation.md#historical-migration-profiles) for one rehearsed v0.1.0 full imagery product. Require the reviewed file-list digest, a verified off-volume backup and exact typed confirmation.
- Add local `vtor-post-cleanup` verification of the receipt, recovery files, isolated reconstruction, graph and unsplit VQA replay.
- Document the separate goal of reproducibility between fresh builds starting from the golden dataset.

# v0.19.9 — Isolated recovery rehearsal

- Add [vtor-rehearsal](docs/v0.19_vtor_consolidation.md#historical-migration-profiles) to verify a private historical imagery archive and generate an exact file proposal.
- Scan for new references and split locks. Check selected products and retained counterparts without repeating the complete canonical hash pass. Keep all original files intact.

# v0.19.8 — Native unsplit replay and retirement review

- Use one measurement builder for VTOR and legacy unsplit requests. Verify previously generated inputs before reusing their sample IDs.
- Add local `vtor-replay` and [vtor-retirement](docs/v0.19_vtor_consolidation.md#historical-migration-profiles) checks. Compare one projection with a successful two-input receipt.
- Inventory generated files, archive availability, split locks, historical imagery and manifest references without moving or removing products.

# v0.19.7 — VTOR snapshot consumers and terminal output

- Open all seven layers through a verified Catalog. Migrate the enhancement and vessel notebooks to read-only queries. Keep metadata generation available through the existing script.
- Add local [consumer validation](docs/v0.19_vtor_consolidation.md#validate-snapshot-consumers) for historical queries, induced graph traversal, unsplit records and in-memory VQA equivalence. Existing split locks and production outputs remain untouched.
- Group validation stages, color terminal statuses and render tqdm progress in place. Keep logs plain and print native paths on their own lines.

# v0.19.6 — Isolated VTOR parity and validation logging

- Add the local [vtor-parity rehearsal](docs/v0.19_vtor_consolidation.md#rehearse-scientific-parity) from retained preparation checkpoints. Verify regenerated imagery, compare all 79 relations, reload the graph and check warm reuse.
- Use numbered VTOR stages, periodic line-based progress and elapsed seconds. Record separate assembly times and peak memory in the consolidated local report.
- Retain the reviewed candidate, audit, historical products and split locks. Consumer migration and cleanup remain pending.

# v0.19.5 — Directional recovery reconciliation

- Confirm the v0.19.4 raster comparison. Add five [candidate relations](docs/v0.19_vtor_consolidation.md#directional-recovery-reconciliation) to a version 4 VTOR snapshot.
- Share the v0.3.0 calculation with the legacy diagnostics. Rebuild from selected columns, resolve each candidate image to its raster and compare six historical artifacts without regenerating plots.
- Retain the original audit, reports and all imagery. Use the same local `vtor-build` command and single receipt. No split, identity or production label changes.

# v0.19.4 — Raster geometry and orientation evidence

- Extend the candidate snapshot with 11 [raster relations](docs/v0.19_vtor_consolidation.md#raster-review). Preserve withheld attempts, debug geometry and separate native and ground bearings.
- Verify channel components, scene coverage, parent and mask associations, inverse transforms and compact crop offsets. Keep all directional decisions provisional.
- Share the Phase 8 read and projection writer. Use the existing local `vtor-build` profile, original audit and single receipt. No cleanup or consumer migration.

# v0.19.3 — VTOR metadata and eligibility

- Record researcher acceptance of the v0.19.2 comparison. Extend the candidate index with 13 [metadata relations](docs/v0.19_vtor_consolidation.md#metadata-review) and a verified reader.
- Check original and completed claims, static donors, constraints, grouping, screening, omission causes and processing membership. Retain separate task candidates and all omitted records.
- Keep the same local `vtor-build` profile and baseline. Existing scientific rules, graph topology, split, VQA and historical files remain unchanged. Workstation comparison passed.

# v0.19.2 — VTOR runtime and validation reporting

- Reuse the verified preparation and measurement view in the same run. Share the structural writer. Recheck file hashes when reusing successful component checks. Keep one independent graph replay.
- Rank identical dimension vectors once per block. Preserve distinct-group limits, exclusions and lexical ties. Simplify the identifier conflict check for partial records.
- Add stage timings and a single local build receipt with a Markdown summary. See the [comparison procedure](docs/v0.19_vtor_consolidation.md). Full-corpus comparison subsequently accepted.

# v0.19.1 — Unified VTOR builder and upstream measurement inputs

- Build a separate measurement view from verified checkpoints and metadata. Preserve the complete structural population and the existing scientific kernels.
- Index immutable components in a candidate snapshot. Support offline construction without an unsplit export and verified imagery reuse for the comparison run.
- Add the private [vtor-build validation profile](docs/v0.19_vtor_consolidation.md) for audited input and relation comparisons. No migration of readers, split, VQA or cleanup.

# v0.19.0 — VTOR baseline and migration audit

- Record acceptance of the v0.18 candidate model and [D32–D43](docs/v0.19_vtor_consolidation.md).
- Add the local-only vtor-audit profile, field and artifact inventory, parent and roster verification, private review notebook and migration matrix.
- Preserve existing algorithms, products, locks and receipts. No dataset regeneration, cleanup or promotion. Workstation audit subsequently reviewed for the v0.19.1 comparison.

# v0.18.4 — Windows VTOR parent-resolution test compatibility

- Verify parent directory identity and manifest fingerprints independently of Windows extended-length path spelling. Preserve the production resolver, scientific policy, artifact schemas and fingerprints. Researcher subsequently accepted the candidate evidence model.

# v0.18.3 — Proposed vessel-centered VTOR evidence and association review

- Add a separately verified Parquet enhancement with product, match, patch, band, raster lineage and review evidence. Reuse the three VTOR parents and every legacy target and event ID.
- Extend the transient MultiDiGraph with singleton encounters and keyed candidate links. Add append-only decision previews, explicit query scope, a Python notebook and the local-only `vtor-vessel` profile.
- Add the [model, diagram and review procedure](docs/vtor_vessel.md) and [schema inventory](docs/vtor_schema.md). Scientific acceptance and workstation validation remain pending. No membership, donor, kinematic, golden data, imagery, split or VQA changes.

# v0.18.2 — VTOR graph modeling and evidence-based vessel entity resolution

- Add a transient NetworkX MultiDiGraph backed by fingerprinted typed Parquet node/relationship products, preserving all VTOR structural rows and source lineage. No database server.
- Add identifier-conditioned partial intrinsic blocking, exact simultaneous AIS position discovery, strong-identifier component reconciliation proposals, historical MMSI and combined Time span/scene review, potential original other-take static donors, and aggregate graph diagnostics. No automatic accepted membership or value promotion.
- Record D16–D31, add graph validation and report/CLI paths, and defer kinematic validation beyond v0.18. No golden data, imagery, split or VQA changes. See [VTOR graph](docs/vtor_graph.md).

# v0.18.1 — Multi-attribute vessel identity and spatiotemporal diagnostics

- Correct pandas GroupBy `observed` attribute collision in static-support availability reporting; add direct numerical regression and assert plot generation in the report round-trip test.

- Add candidate-only cross-group identity discovery, explicit blocking audits, source-specific similarity, observed identifier history, geographic residuals, dynamic payload fingerprints, and potential static other-take support. Preserve v0.18.0 structural membership and all existing scientific policy. No motion projection or new acceptance decisions.
- Add identity report and validation profiles; improve structural population axes and temporal ECDF presentation. Record researcher acceptance of v0.18.0 and future COG/SOG kinematic validation scope.

# v0.18.0 — VTOR structural foundation

- Add candidate-only normalized Vessel, Time, Observation, Raster, source evidence, association, and eligibility relations with full canonical accounting, 1200-second temporal upper bound diagnostics and verified existing imagery lineage. No new scientific membership or measurement rules, split or VQA.
- Add local structural reports, synthetic regression tests and opt-in VTOR validation profile. See [VTOR](docs/vtor_data_model.md) and [decision register](docs/v0.18_scientific_decision_register.md).

# v0.17.14 — Geometry feature closure and Windows ETL path fix

- Normalize the reporting-to-ETL Windows path boundary without weakening checkpoint relocation or manifest guards. Verify the omission inventory against the exact unsplit input lineage. Add three regression cases covering drive/UNC/ordinary paths and mismatched manifests.
- Final local directional-recovery validation passed 446 tests and all four stages; see [Issue #12](https://github.com/dframirez-usmc/OpenSARShip-Research/issues/12#issuecomment-7740722425).
- Consolidate the [scientific decision register](docs/v0.17_scientific_decision_register.md), accepted and deferred scope, findings, artifact guidance and code rationale. Closure changes are documentation/comments only after the validated patch. No new split, production VQA promotion, empirical length correction or canonical changes.

# v0.17.13 — Final geometry and sensor quality accounting

- Add one-knot conditional exact-zero H/C rates, endpoint transfer residuals, ground-plane eligibility, AIS message/navigation population, matched measurement/provenance transitions, omission ledger and temporal candidate links.
- Adopt Ground-plane SLC display terminology; preserve internal artifact keys. Restore the accepted conditional candidate heading withholding rule; no production directional label promotion. Preserve source values and separate candidate eligibility from upstream omissions.

# v0.17.12 — Directional conflict and scientific diagnostics refinement

- Retain frame-qualified H during conflict review; withhold conflicting C, report exact-zero concentration without treating north as missing. Add independent diagnostic numbering, raw H/C overlays, explicit render failures and fallback images. Suppress the reviewed multi-target GRD chip in upstream omissions (canonical files unchanged). Expand matched-frame, manual-axis, relative-length, AIS conflict, paired M* provenance, donor-opportunity and common-metric image diagnostics; keep raster transform and adaptive chipping unchanged. Candidate labels are not production VQA labels.

# v0.17.11 — Directional recovery report publication fix

- Use a fingerprint-named staging directory with Windows extended-length paths, verify its manifest before atomic publication, and verify the published report again. Regression tests exercise real manifest validation, publication, and rejection of tampered artifacts. No changes to imagery, scientific policies, VQA, or split membership.

# v0.17.10 — Directional recovery and measurement review

- Freeze the provisionally accepted compact raster policy. Add split-independent directional recovery candidates, independent position/direction gates, 2°/6° sensitivity policy, same-take missing-only geographic donors, M-axis-first adjudication, matched frame/length diagnostics, and review figures for unconfirmed location associations. Withhold three reviewed manual SAR length measurements and severe measurement discrepancies from VQA without excluding observations. No automatic directional VQA promotion or multichannel radiometry.

# v0.17.9 — Windows long-path raster integration fix

- Use extended-length filesystem paths for ground-plane imagery staging, verification and publication, retaining complete content fingerprints and relative catalog paths. Exercise real TIFF and debug artifact creation and reuse in deliberately long workspaces. No changes to geometry, angular math or eligibility thresholds.

# v0.17.8 — Full-width adaptive SLC chipping

- Preserve all valid horizontal pixels; adapt height from 2:1 for small widths to square for large widths, expand to retain the two-pixel real endpoint border. Remove independent three-pixel length gate. Save failed real-pixel debug crops separately; flag geometry eligibility for VQA without modifying existing VQA generation. Preserve both native slant-image and ground-plane angular evidence, including inverse-transformed conditional M*.

# v0.17.7 — Strict valid-pixel SLC chips

- Prohibit all artificial padding in compact enhancement rasters; require two real pixels around the transformed endpoint bounding box, retain target sampling gate, and allow shifted rectangular crops with height <=2x width. Remove arbitrary minimum dimension. Maximize valid context within proportional requested size, verify every output mask and endpoint measurement, and redirect legacy bulk export to strict policy. New content-addressed v0.3.0 product; prior products unchanged.

# v0.17.6 — Mask-aware ground-plane quality candidates

- Prefer target-proportional squares with at most 10% actual mask padding; fall back to centered rectangles no greater than 2:1, with minimum target length 3 pixels, minimum dimension 6 pixels and a one-pixel valid endpoint/center guard. Preserve native imagery and candidate-only orientation. Add actual quality review, location-only donor diagnostics and opt-in Enhancements integration/validation. No changes to VQA, source data or existing angular gates.

# v0.17.5 — Ground-plane validation evidence import fix

- Import the file fingerprint helper in the ground-plane evidence collector. Add synthetic regression coverage for successful evidence collection, JSON round-trip, sanitized publication, rendering failure and population mismatch. No changes to ground-plane geometry, report generator, data-product schema or scientific acceptance policy; reuse existing verified artifacts.

# v0.17.4 — Target-proportional SLC candidate chipping and scientific review

- Add actual native/derived/cropped raster reports and a separate optional compact enhancement, empirical native sizing analysis, same-data-take identity/geospatial pairing, conditional orientation diagnostics and threshold sweeps. Improve population plots, held manual overlays and progress logging. No changes to existing acceptance gates or VQA label selection.

# v0.17.3 — Developmental reference regression correction

- Replace the obsolete historical-equivalence test with explicit synthetic checks for matching and divergent scientific interpretations, missing committed references, strict canonical inventory/width-migration fingerprints and reference immutability. No changes to preparation runtime policy, geometry algorithms or data-product versions.

# v0.17.2 — Ground-plane raster manifest correction

- Verify nested raster/mask artifacts with a dedicated strict manifest, including record coverage and prepublication checks; correct TIFF signature dispatch. Preserve previous unverified candidate products. No geometric threshold or golden-source changes. Treat historical interpretation counts/fingerprints as comparison evidence; reconcile preparation, enhancements and split against current records and preserve strict physical source and lineage gates.

# v0.17.1 — Canonical-only ETL recovery

- Recover from a stale or missing finalized preparation checkpoint after cleanup using explicit canonical-only setup. Require exact current canonical source and the existing reference; skip archives, repair, XML migration and legacy relocation. Rebuild and verify Phase 2–9, then update the active preparation pointer. Keep integrity read-only and preserve failed-run evidence. No scientific label or raster algorithm changes.

# v0.17.0 — Geometry Improvements (initial candidate)

- Add named split/unsplit extracts and conditional SLC ground-plane raster generation, affine annotations, masks and synthetic tests. Full-corpus review pending.

# v0.16.5 — Single independent donor recovery and geometry handoff

- Accept one independent original donor data-take for static numeric recovery, excluding the recipient take and preserving all identity, object, validity and agreement checks. Record single/multiple support tiers and VQA flags; dynamically verify support accounting. Prior v0.16.4 audit predicts 515 additional retained missing-field recoveries, zero benefit from doubling tolerance under the prior policy. Rebuild enhancement v5 and split v7; preserve verified v4/v6. No direction/geometry changes. Consolidate current scientific policy, contributor documentation, and v0.17 starting prompt. Full-corpus validation pending.

# v0.16.4 — Course/manual conflict and dynamic enhancement accounting

- Remove historical completion-count lock; reconcile current manifest-verified record accounting. Keep source fingerprints and population checks. Apply speed-first C eligibility and a >45° C/manual veto without suppressing H; retain uncorroborated M when C is rejected and H absent. Preserve existing numeric recovery gates and add detailed donor sensitivity reports for review. No SLC resampling or geometric recovery.

# v0.16.3 — Final review regression fixes

- Restrict the manual-only geographic exception to explicitly eligible uncorroborated M. Correct the diagnostic fixture and manual reference assertion; test native M-only VQA behavior and chronology rendering. Synchronize the review notebook and guidance.

# v0.16.2 — Final curation review patch

- Keep valid H during severe H/C conflict, withhold C; allow native uncorroborated M when no usable physical reference is reported. Maintain 30° manual tolerance and 2.5 kt course minimum, 45° conflict threshold; threshold sensitivity is diagnostic. Restore plausible same-IMO registration histories with disjoint observed date ranges and consistent AIS length; unresolved groups remain quarantined. Enable static recovery using matching IMO and existing donor consensus. Four image panels per review page, clearer held vectors, compact reporting and identity chronology. Geographic recovery and resampled chip creation deferred.

# v0.16.1 — Quarantine regression and diagnostic coverage

- Correct legacy test expectation for quarantined manual length. Add synthetic report rendering test, source-heading missingness detail, C/M-without-H count and conditional geometry summary. New VQA product version v0.7.0 and registry v0.6.0.

# v0.16.0 — VQA improvements

- Independent provisional H/C/M curation; 30° manual tolerance, 2.5 knot course minimum, >45° moving H–C conflict, no temporal omission; C fallback for manual. Quarantine conflicting identity observations and images. New scientific baseline and split required.

# v0.15.5 — Report CLI argument syntax fix

- Fix report-option detection syntax identified by CI during v0.15.4 test collection. No scientific baseline changes.

# v0.15.4 — Composable validation and unsplit analytical reports

- Remove redundant declarative validation JSON schema and its dedicated test. Runner and publisher share the allowlisted workflow grammar; explicit Python report checks remain authoritative.
- Compose ordered setup/enhancements/unsplit VQA/split/split VQA workflows, with software preflight once and mode-specific evidence. Suppress large publication tables in approved noninteractive runs; preserve exact payload on GitHub and preview on request.
- Extend report CLI to enhancement-derived inputs and verified VQA products, without split optimization or label changes.

# v0.15.3 — All analytical reports command

- Add `generate_reports.py --diagnostic all` to generate every report family in dependency order, resolving the split once and sharing geometry. Default TRAIN-specific angular/visual reports; explicit `--split both` produces separate TRAIN/TEST reports.
- Document report arguments and add dispatch/invalid-option regression tests. No scientific dataset construction or baseline changes.

# v0.15.2 — Validation schema location and contributing protocol

- Recognize the existing relocation of the validation report schema to `tools/validation/report_schema.json`; test schema identity, profile and state consistency without introducing a runtime dependency.
- Add CONTRIBUTING.md as the durable human-directed development, scientific design, validation, and release protocol; link it from the main README and validation guides.
- No intended changes to scientific algorithms, eligibility, data schemas, split membership, or dataset generation. No data rebuild required solely for this patch.

# v0.15.1 — Optional historical path migration fix

- Skip absent legacy paths while refusing symlinks and reparse points; verify existing destination ancestors and preserve legacy receipts unchanged.
- Add empty-workspace and archive migration tests after v0.15.0 CI detected a missing-directory regression.

# v0.15.0 — Unsplit VQA and comprehensive validation

- New unsplit VQA from verified enhancement lineage, without MILP or TRAIN/TEST assignment.
- Shared image eligibility; full validation runs software checks, setup, enhancements, unsplit VQA, independent split and split VQA.
- Default new MILP budget 100 seconds. Existing locks retain original solver budget.
- Developmental baselines may change; no golden release promotion.
- Move reference fixtures byte-for-byte to tests/reference_snapshots; migrate verified legacy task products and archive path-bound legacy preparation.
- Include figure interpretation guides and native absolute output paths; destructive cleanup includes developmental outputs.
- Publish a comprehensive summary and separate evidence comments for both VQA input modes.

# v0.14.0 — Release-series validation and final output ownership

- Route explicitly authorized aggregate validation evidence by tested software major/minor version; patches and post releases reuse the same issue.
- Record software and experimental split versions in validation evidence; distinguish non-default split commit statuses.
- Publish final TRAIN/TEST and VQA datasets in outputs/; preserve legacy products and embed the exact split lock in new split exports.
- No scientific selection or answer policy changes. Full local acceptance pending.

# Changelog

## 0.13.7 — Report interfaces and label-level annotation omissions

- Move analytical CLI to reports/generate_reports.py, retain shared methods in src. Add pre-split population figures, conflict detail, time-window sensitivity, and crop-registration diagnostics.
- Preserve observations with conflicting identity evidence where otherwise usable; set identity-dependent effective labels to null in an explicit upstream ledger, keep original evidence. Keep independent manual length. Suppress affected VQA and split task eligibility.
- Normalize signed crop bounds under assumed unchanged raster axes, record candidate center offsets and independently evaluated disagreement flags. Reorder primary directional status; retain 120-second temporal threshold pending review. No unverified flips or new independent geometry approval.


## 0.13.6 — Completed-label VQA and provisional angles

- Use completed taxonomy and static labels in both partitions, one question per field; retain original evidence, donor identifiers and review flags. Enable existing corroborated heading/manual candidates and temporally qualified course candidates on shape-compatible native chips as provisional, not independently verified directions.
- Add length/width aspect ratios, cross-source geometry review, tonnage availability by source/product, and exact singleton image-pair accounting. No statistical imputation or new split solve.


## 0.13.5.post5 — Detailed eligibility diagnostics

- Add a local-only, verified existing-split eligibility diagnostic with original/completed classification support, dual singleton intersections, omitted observation and identity details, angular availability cross-tabs and signed crop bounds hypotheses. No scientific eligibility or label changes; no new optimization.


## 0.13.5.post4 — Core script consolidation and validation names

- Consolidate four orientation/geometry entry points into core scripts; keep diagnostic library functionality and explicit no-solve diagnostic modes.
- Rename validation profiles to unit-tests and split-data, retaining legacy aliases and historical publication compatibility.
- Document observed versus recovered VQA answer lineage and open scientific issues. No scientific generator, eligibility, split membership or VQA schema changes.


## 0.13.5.post3 — VQA-only singleton classification suppression

- Restore otherwise eligible singleton observations; no whole-observation rarity omission.
- VQA v0.4.0 counts completed classification support per observation, field and selected population, with equal observed/recovered/inferred support. Suppress only singleton classification questions; preserve original labels and provenance. Audit per-class completed and emitted partition support and null effective-label records. Existing TEST/recovered TRAIN emission safeguards unchanged.


## 0.13.5.post2 — Destructive cleanup and dual-singleton policy

- Rename cleanup_debug.py to destructive_cleanup.py. Preserve the enclosing active preparation report run containing final_audit. Preview every file and directory with sizes; recheck inventory before applying.
- Omit only when both completed fine-grained types are singletons. Include recovered and inferred classifications equally, retain provenance and support counts; missing types are not singleton evidence. Omission product v0.2.0.


## 0.13.5.post1 — Reporting fix, cleanup and upstream omission ledger

- Fix publication state namespace collision. Preserve validation-state allowlist.
- Add explicit dry-run-first cleanup for generated reports, split/VQA products, and optional Enhancement metadata and inactive preparation runs. Preserve active Phase 2–9 and source data.
- Add split-independent omissions: non-vessel/ambiguous objects, conflicting identity/canonical groups, native-patch quality and iterative observed fine-grained singleton pruning in either taxonomy. Mothball Patch_RGB. Keep full audit catalog and constraint graph; export only usable, retained observations/images. Pin omission policy to new split lock. Reuse upstream geometry rather than refit filtered controls.


## 0.13.5 — Upstream directional label candidates and grid correction

- Build split-independent geographic geometry and conservative AIS/manual orientation adjudication as the third enhancement. Propose exact 180-degree manual reversals, quarantine conflicts and missing/time-inconsistent evidence, preserve source values and per-image registration diagnostics.
- Export versioned orientation records into subsequent split products; require the current enhancement before split export/optimization. Split policy and objective unchanged. Withhold all raw directed manual VQA labels until coordinate acceptance.
- Decouple nominal metric grid eligibility from absolute chip-center registration; add visible grid lines, explicit crop diagnostic reasons and proposed manual directions in review PNGs. Add focused aligned/reversed/quarantine sampling.
- Preserve old frozen splits and existing artifacts. Use a new v3 split for fresh experiments.

## 0.13.4 — Angular agreement modes and metric grid visualization

- Add observation-level circular direction analysis with heading normalized to 180°, signed and absolute differences, mutually exclusive angular bins, and speed/navigation-status/orbit/product/time-offset breakdowns. Separate GRD candidates, withheld SLC fits and rejected geometry.
- Add a local ground metric grid to visual inspection: fitted EN Jacobian where available; otherwise nominal range/azimuth scale conditional on crop registration. Preserve exact sampling sequence and original raster orientation. Add optional flat-sea SLC aspect preview.
- Add TRAIN-only angular validation and aggregate GitHub reporting. No source mutation, label reversal, SLC label activation or VQA regeneration.

## 0.13.3 — Local visual review of geographic-to-image geometry

- Add seeded stratified image sampling by product, polarization, representation, actual file signature, orbit pass, source dataset and geometry tier. TRAIN is the default; SLC/rejected cases remain diagnostic only.
- Render side-by-side native-orientation SAR images and direction overlays with raw AIS and XML values, Jacobian-derived north/heading/course, manual bow, circular differences and reversal diagnostic. Render uint8, color, numeric and complex TIFF without changing raster axes; explicitly mark unregistered chips and withheld hypotheses.
- Write fingerprinted local PNG contact sheets, per-image and stratum CSVs, display failure accounting and verified manifests. No automatic correction, VQA label changes or source downloads.

## 0.13.2 — Offline geographic-to-raster geometry candidate enhancement

- Add a local pixel-to-east/north Jacobian estimator using author-provided SAR center coordinates, held-out local control residuals and independent scene-corner orientation checks; do not use vessel heading, course or manual bow annotations in fitting.
- Generate versioned observation-level geometry and candidate AIS directional labels, with conservative spatial support, scale, residual, stability and raster-shape gates. SLC remains withheld pending swath/burst registration. All candidates are separate from accepted VQA outputs.
- Add an opt-in geometry validation profile publishing only aggregate availability, residual and rejection metrics. No source downloads, split changes or VQA regeneration required.

## 0.13.1 — VQA language, collection geometry and metadata coverage

- Standardize vessel terminology, length/width wording, manual annotation prompts, tonnage explanations and chip-aware collection context.
- Add explicitly derived grazing angle, local ground-range sampling and native/ground sampling geometry; omit unverified squint and spatial resolution placeholders.
- Do not label geographic AIS course/heading as image angles. Retain the source values in inputs and audit competing North_Direction rotation signs on nominally square GRD images. Defer transformed targets until the source frame is verified.
- Audit actual serialized metadata nulls and remove globally all-null optional nested fields, retaining essential image-loading fields and a common TRAIN/TEST schema. Publish allowlisted coverage and complete aggregate skip accounting.
- Increase the default fresh-solve MILP budget to 1,000 seconds; existing frozen split versions are unchanged. Preserve known non-vessel exclusions and the original evidence catalog. K-fold is deferred.

## 0.13.0 — Versioned split exports and SAR visual question answering

- Preserve the accepted v1 benchmark; allow isolated named split variants with explicit fresh-solve authorization, a default 600-second MILP budget and elapsed-budget progress display.
- Export comprehensive independent TRAIN and TEST observation-level Parquet inputs with nested full physical image catalogs, taxonomy and reconstruction evidence, verified manifests and exact membership fingerprints.
- Generate deterministic typed Parquet VQA records with source-specific questions, raw short labels, formatted answers, collection metadata and context, image format/geometry/polarization metadata, explicit skip accounting and readback checks.
- Default to eligible Patch_Uint8 views, observed labels and source-raster manual orientation. Optional same-vessel recovered TRAIN labels require all donors in TRAIN; TEST remains observed-only apart from derived manual orientation. No cross-standard translation targets or identity leakage in prompts.
- Add Create_VQA_Samples notebook, VQA validation profile and public aggregate evidence. No full-scene download, OSSDD boxes, model training or canonical dataset changes.

## 0.12.2 — Validation terminal status colors

- Color validation step, heartbeat, final and publication status labels in interactive terminals. Add --color auto/always/never and honor NO_COLOR in auto mode. Keep structured evidence and published reports unchanged.

## 0.12.1 — Deterministic local development validation

- Add six fixed local validation profiles with command preview, explicit approval, live stdout/stderr, silence heartbeat, fail-fast execution, and durable local JSON/Markdown reports and raw logs.
- Bind evidence to a clean exact Git commit and checkout-specific Python environment. No automatic Git writes, dependency installation, or remote execution triggers.
- Verify canonical reference, enhancement manifests and baseline counts, frozen membership preflight, Phase 10 readiness and required leakage constraints. Fresh optimization requires explicit authorization; conflicting locks fail closed.
- Add native VS Code Tasks and optional GitHub CLI publication of strictly allowlisted aggregate evidence to issue #1 and commit status. Raw data, paths, IDs, logs and credentials remain local.
- Preserve scientific code, source references, enhancement versions, checkpoint identities and benchmark policy.

## 0.12.0 — Golden dataset and consolidated enhancement workflows

- Fix the final benchmark membership audit after a fresh solve: validate the published split lock on disk rather than a variable initialized only during reuse/import. Regression coverage exercises fresh, reused and imported lock publication and exact-ID mismatch detection.

- Consolidate user entry points into setup_dataset, build_enhancements and experimental_split; merge taxonomy and reconstruction notebooks.
- Only setup may prepare or repair canonical source data. Later workflows validate exact paths, hashes and scientific lineage and fail without repairing source data.
- Store generated metadata, ETL, benchmarks and figures under enhancements/; retain previous datasets under archived/recovered_datasets/. Preserve historical products and old ETL in place until explicitly archived.
- Fix cached preparation step headings; retain canonical reference and scientific policies. New generator provenance requires taxonomy 0.2.2 and observation reconstruction 0.1.2.
- Revalidate and import exact historical TEST IDs when available; refuse ambiguous historical memberships. No changes to optimization objectives or scientific targets.
- Sentinel-1, OSSDD and VQA remain planned.

## 0.11.1 — Standardized MarineTraffic width terminology

- Rename the active XML field to `Width_extreme`, the normalized field to `mt_width_extreme_m`, and all corresponding raw fields, task keys, reports, figures and documentation. Preserve physical values and extreme-width measurement semantics.
- Migrate only verified canonical XML in private staging; verify exact reversibility to pinned historical bytes, preserve previous dataset and user additions, and roll back on failure. Fresh installations replay the same transformation after upstream repair and filename standardization.
- Establish `standardized_width.json` only after scientific equivalence against the immutable historical reference. Regenerate ETL under a new receipt; reuse thereafter.
- Publish taxonomy 0.2.1 and observation reconstruction 0.1.1 without overwriting previous products. No split is generated or changed by setup.

## 0.11.0 — Observation-centric reconstruction

- Add verified observation/image/product/group relationships and original Phase 6 edge evidence in a separate immutable metadata product (schema 0.1.0).
- Preserve both taxonomy namespaces; report remaining classification gaps, provisional AIS candidates and reported non-vessel/ambiguous structure cohorts. Do not introduce an unsupported numeric code or new split.
- Add source-specific static measurement recovery with direct accepted identity, independent donor takes, consensus screening and full donor provenance; evaluate observed records with recipient data-take held out.
- Add task-level observed/completed candidate masks, per-vessel measurement variation, CLI, notebook, and verified observation/image readers. Canonical ETL, reference, taxonomy policy and benchmark assignments unchanged.

## 0.10.1 — Documentation and research roadmap

- Strengthen project motivation, status and quick start; add a documentation index.
- Consolidate structural repair and filename standardization; update validation/reference and research-method guides to reflect current verified workflow.
- Add planned observation reconstruction, Sentinel-1 enrichment, OSSDD integration, benchmark, VQA and rights-aware publication guides. Separate proposed features from implemented functionality.
- Documentation maintenance only: no changes to processing algorithms, data manifests, taxonomy policy, checkpoint logic or benchmark membership. Software version metadata updated; no scientific reprocessing required solely for this revision.

## 0.10.0 — Independent source taxonomies and identity-based completion

- Add historical ITU-R M.1371-5 and current M.1371-6 codebooks, complete byte-domain audit, published MarineTraffic grouped IDs and explicit semantic crosswalks. Keep the 0–99 base ETL normalization unchanged; regional interpretation is a TODO.
- Preserve independent observed AIS and MT views; generic Other/Reserved labels remain source evidence but are insufficient for completed labels. Disagreement is diagnostic, not a veto.
- Complete missing labels from directly matched, nonconflicting candidate vessel observations with unanimous original source evidence before one-way cross-standard translation. No imputed donor, circular inference, operational qualifier propagation, or final hybrid label.
- Publish supplementary schema v2 (taxonomy 0.2.0), numeric audit CSVs, completion and review JSONs, vessel-group index, and verified reader. Legacy v0.1.0 artifacts remain readable. Existing canonical data and split unchanged.

## 0.9.0 — Source-preserving vessel taxonomy enrichment

- Add independently versioned provisional taxonomy policy (0.1.0), source-specific mapping and conservative hierarchical resolution informed by AIS/MarineTraffic/IMO/FAO/EMSA documentation.
- Preserve raw XML type values, filename/directory labels and image associations; abstain on conflicts and keep reported forms separate. Export verified per-product JSON, support/crosswalk/review and provenance manifest under labels/.
- Add shared generator and verified reader, thin harmonize_taxonomy CLI, matching notebook, historical audit replay profile, and regression tests. No changes to canonical reference, source files or benchmark.
- Remove periodic elapsed-time heartbeats that interrupt tqdm; compact inventory logging. Narrow exact-hash compatibility transition for the v0.8.0 inventory logging-only change; all other checkpoint integrity checks remain strict.
- Features increment minor version; fixes and minor enhancements increment patch version. No v1.0.0 software release until planned features are implemented.

## 0.8.0 — Canonical validation with preserved user additions

- Include the researcher's committed scientific reference without changing its values. Require it and cross-check against the pinned preparation manifest.
- Count all physical files, then always verify exact expected paths, sizes and SHA-256 hashes. Extra regular entries are separately reported and not a reason to rebuild.
- Scope inventory and canonical filename audits to manifest-listed source files. Persist the scope in the ETL checkpoint configuration.
- Preserve the entire prior dataset under a unique `labels/recovered_datasets/` location on a necessary rebuild; restore it on ordinary failure.
- Add the separate local `labels/` workspace and read-only `audit_dataset()` helper. No supplementary label schemas or scientific split changes are introduced.

## 0.7.0 — Canonical preparation and corrected reference capture

- Add one convergent preparation API, thin setup/split scripts and shared notebook entry points; require all three pinned original archives.
- Replay reviewed exact-byte filename and documentation mapping from a source-controlled manifest, avoiding the pre-rename scientific ETL.
- Validate/reuse the canonical dataset after deleting generated reports/outputs; rebuild noncanonical data privately and rollback ordinary publication/ETL failures.
- Move implementation into shared source modules and remove the duplicate legacy master stage.
- Correct catalog-eligible observation count to 15,697 based on the v0.6 run; six native single-pixel exclusions remain, and the benchmark excludes the degenerate native observation. Report only mismatching reference fields and distinguish capture from comparison.
- Preserve the existing experimental split and eligibility policy. New supplementary JSON/task labels are deferred pending schema and requirements.
- GitHub base remains `3882a6c`; this release includes the locally delivered v0.6 changes. The full scientific reference remains pending local capture.

## 0.6.0 — Standardized reference profiles and image-retention policy

- Verified every tracked v0.5.0 ZIP file against GitHub `main` commit `3882a6ceb08c0bf341291b1fc8b54a548a74cb01`.
- Preserve shape-mismatch alternate crops and source associations; retain single-pixel/low-information exclusions and explicit decode/hash eligibility gates.
- Add interactive confirmation before missing original archives are downloaded; `--yes` authorizes unattended downloads, `--offline` forbids downloading.
- Replace inventory separator banners with whitespace-separated dataset labels.
- Preserve original reference counts and add explicit repaired, standardized and standardized-consolidated profiles with checkpoint identity tracking.
- Capture reviewed portable file/hash, association, grouping and eligibility fingerprints from verified completed audits/checkpoints; compare without modifying a committed reference.
- Use a new notebook output root `consolidated_v6`; no actual full-corpus v0.6 run yet.

## 0.5.0 — Controlled filename publication and research-quality exclusions

- Reconciled GitHub main at `ad33421d9eb40085d1c1993b0abd956720a98845` with the locally tested v0.4.0 code; preserve checked-in notebook filenames and settings.
- Recognize fullwidth-hyphen and legacy lossy callsign placeholders as missing with explicit repaired-placeholder provenance; preserve XML bytes.
- Split compact acquisition/JPEG proposals and preserve complete compressed audit. Add literal JPEG integer fields, independent filename and association confidence, source paths, and optional paired review PNG sheets.
- Reuse prior metadata-backed audits after complete path/size/hash verification; optional same-code ETL checkpoint reuse.
- Add explicitly approved, scoped case-safe rename transactions, verified post-rename ETL, actual ID mapping, rollback and interruption recovery.
- Optional checksum-identical ReadMe consolidation with provenance and population accounting.
- Phase-8 research eligibility and benchmark filtering exclude low-information/single-pixel images and shape-mismatch JPEGs with usable acquisition alternatives; no physical image deletion.
- Shared tqdm-style progress for script operations; fresh notebook output root `consolidated_v5`.

## 0.4.0 — Lossless XML completion and filename audit

- Added exact, reversible GB2312 callsign placeholder repair with strict validation and existing byte-level provenance.
- Adopted confirmed stable script names `setup_opensarship_data.py` and `bugfix_opensarship_files.py`.
- Added `standardize_filenames.py`: fresh full ETL, collision-aware metadata-backed filename proposals, old/new image IDs, class-variation review, and no apply operation.
- Added parser compatibility for known whitespace-formatted class labels and explicit single-polarization JPEG groups, without semantic label changes.
- Preserved historical reference gates and original scientific methods; use fresh notebook output root `consolidated_v4`.
- Baseline reconstructed from the prior delivered ZIP and patch; GitHub HEAD and subsequent notebook renames were unavailable for verification.

## 0.3.0 — Structural harmonization

- Integrated stable setup and repair scripts into the consolidated 0.2.0 research repository.
- Added required RAR dependency and executable preflight, selected-source transactional extraction, compressed provenance manifest and reference population checks.
- Added image binary format inspection and byte-preserving extension corrections, conservative XML repair and original XML backup, audit-only mode and explicit lossy-text opt-in.
- Preserved prior research library and both notebooks; adapted source-directory resolution and original uint8 label spellings. New notebook output root avoids stale checkpoints.
- Added failure-injection, format and XML tests, and Windows/macOS/Linux CI matrix.
