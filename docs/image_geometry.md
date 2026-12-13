# Offline geographic-to-image geometry enhancement (v0.13.2)

**Candidate-only, local acceptance pending.** No Sentinel-1 product, orbit or image downloads. The existing split inputs contain normalized SAR center pixel/geodetic coordinates, scene-corner metadata, sampling spacings and raster dimensions. Availability and actual coordinate consistency are measured, not assumed. Original acquisition XML is retained in Phase 4 (df_acquisition_xml); if the current controls fail, inspect the retained XML for native geolocation grid/tie-point data before deciding on external annotation-only recovery.

## Method and scientific assumptions

The author-provided Center_x/Center_y and Center_latitude/Center_longitude are *candidate* correspondences, not independent surveyed GCPs. For each observation, gather unique nearby centers in its same exact product, excluding the target center and duplicate pixel coordinates. Convert latitude/longitude to WGS84 ECEF at sea level, then local east/north coordinates. Fit a local affine Jacobian with up to 24 neighbors within 30 km. Refuse extrapolation outside the convex hull. Compute the held-out center residual, analytical leave-one-out residuals of neighbors, scale/orthogonality consistency with nominal native spacing (conditional ground projection for SLC), and directional stability comparing 12-neighbor and full fits. Require agreement with the local derivative of a coarse bilinear corner model. Resolve its corner ordering among eight swaps/flips using only pixel/latitude/longitude correspondences and a minimum score margin. These scene corners are a cross-check, not a claim of precise geolocation. Thresholds are explicit preliminary engineering gates, not empirically validated precision requirements.

For J = d(east,north)/d(x,y) and true bearing b, solve J d = (sin b, cos b). Image bearing is atan2(dx,-dy) modulo 360, clockwise from raster up. This accounts for reflection, rotation and anisotropy; no use of AIS course, heading, speed or manual bow in fitting or choosing geometry. Control coordinates from both partitions are permitted for this candidate sensor calibration; no target labels are used to calibrate geometry. The center positions originate from the dataset authors and may have registration/selection dependencies; do not claim independent absolute geolocation validation.

Only GRD candidates passing the gates receive candidate bearings. SLC is withheld even when local fits pass, because original swath/burst and chip-to-source mapping are not established. Shape/extent agreement for eligible Patch_Uint8 is a necessary, not sufficient, indication that the source pixel frame is preserved. Candidate bearings are therefore **not published as VQA labels**. Train-only manual bow/heading residuals (directed and axial) are diagnostic; no target-label-driven fitting or test-set calibration. North_Direction agreement is reported without assuming its meaning or automatically selecting a convention.

## Execution

    python tools/validate_release.py --profile geometry --split-version v2 --publish

or without GitHub publication:

    python reports/generate_reports.py --diagnostic geometry --split-version v2

Outputs:

    reports/geometry_analysis/v0.1.0/<identity-sha256>/
        geometry_candidates.parquet
        scene_diagnostics.json
        summary.json
        manifest.json

Inputs and all products are fingerprinted. Public evidence contains only aggregate counts and diagnostic errors; source coordinates, scene records and candidate targets stay local. No changes to frozen membership or VQA outputs. A successful execution means accounting and file integrity passed; zero candidate rows is a legitimate result, not geometry acceptance.

## Acceptance / escalation

1. Inspect actual per-field coverage, per-scene controls, candidate counts, rejection causes and local errors.
2. Resolve documented chip-axis convention or verify with independently identifiable raster landmarks/registration; for square crops extent agreement cannot establish orientation. If retained acquisition XML has geolocation grids, use them for an independent calibration check.
3. Confirm GRD transforms across products/passes; for SLC require correct swath/burst coordinate system and chip correspondence. If unavailable locally, seek only exact original annotation XML/measurement GCPs first. Full-scene imagery and orbit-based range-Doppler inversion are fallback major features, not prerequisites for a geolocation-grid-based local derivative.
4. Only then integrate accepted transforms into a newly versioned VQA generator and independently validate coverage, image-frame labels and provenance. Never optimize transformation parameters against held-out vessel labels.

References: ESA Sentinel-1 Product Specification, geolocationGridPointType (line/pixel and geodetic latitude/longitude), and SentiWiki Sentinel-1 Products: https://sentiwiki.copernicus.eu/web/s1-products .


## Visual review (v0.13.3)

Local v0.13.2 validation found 8,147 GRD candidate observations and 77/87 resolved scene corner models. The TRAIN manual/heading comparison (5,965 observations) had 141.52° median directed error but 4.92° median axial error. This suggests a possible bow/stern ambiguity, not a justified global reversal.

Run from the repository root:

    python reports/generate_reports.py --diagnostic review --split-version v2

The default is TRAIN, seed 42, one random distinct observation per populated stratum, three image rows per PNG. Strata use product code (GRDH/SLC/etc.), product polarization mode, resolved image polarization (or native multiband), patch representation, actual decoded file format, orbit pass, source dataset and geometry tier (GRD candidate, SLC withheld fit, other rejected). Empty combinations are not fabricated. The stratum CSV records actual available/selected/rendered populations. This is a diagnostic sample, not an unbiased corpus estimate. To increase coverage or narrow the review:

    python reports/generate_reports.py --diagnostic review --split-version v2 --per-stratum 3 --seed 43
    python reports/generate_reports.py --diagnostic review --split-version v2 --candidates-only
    python reports/generate_reports.py --diagnostic review --split-version v2 --split test

Reserve TEST for verification after TRAIN-side coordinate decisions are frozen. No TEST manual residual is used in geometry fitting; do not use TEST figures to choose a correction. The existing geometry artifact is reused if the input and environment match; --geometry-dir PATH selects an exact existing manifest. --input-dir PATH selects an exact serialized split. Nothing is downloaded.

Every row contains the original raster as displayed (native RGB, uint8 scaling, or percentile-stretched numeric data), the same image with arrows, and numeric diagnostics. True-heading and course values originate from AIS; manual bow from author head/tail coordinates. They are reference annotations, not independent truth. All displayed vectors are clockwise from image up. White UP=0°, cyan N=estimated north, green H=heading, orange C=course, magenta M=manual bow. Lengths are illustrative and intentionally staggered, not speed or vessel length. A magenta circle/square mark raw head/tail when they fall in the assumed source crop. Source-center offset is used only for a matching crop extent; otherwise use the image midpoint and label unregistered. No automatic rotation, flip, transpose of spatial axes, geocoding or resampling. Numeric multiband rendering uses order-independent RMS; no polarization band assignment. Complex images display magnitude. Display stretching is not a training normalization policy. Geographic bearings for accepted-fit GRD are recomputed and compared with saved candidate values. For SLC withheld fits, arrows are dashed hypotheses only; other rejected geometry has no geographic arrows. Standalone JPEG or mismatched crop overlays are explicitly unregistered hypotheses, not verified chip directions. The manual arrow assumes x-right/y-down and is not independently validated. Raw North_Direction and Chip_Direction are printed but not treated as verified image angles.

The numeric column shows true and image bearings, signed circular course-minus-heading and heading-minus-manual differences, axial error, error under an illustrative 180° heading reversal, naive heading-plus-north rotation and its discrepancy from the Jacobian result. The reversal is never applied. Zero speed is marked because course can be unreliable when stationary.

Outputs (all local; no GitHub publication of images or raw data):

    reports/geometry_review/v0.1.0/<SHA-256 fingerprint>/
        geometry_review_001.png
        geometry_review_002.png
        ...
        review_index.csv
        strata_coverage.csv
        render_failures.json
        summary.json
        manifest.json

The script prints the exact directory and image/figure counts. Repeat identical commands to reuse verified output; change seed or sample size for another set. The index links sample number to the image, source observation, page, raw/derived angles, normalization, anchor, and geometric status. Copy the CSV to a separate working file to add review notes; editing a versioned artifact invalidates its hash. Selected image bytes and output PNGs are verified. Decode failures are explicitly recorded and not silently replaced; source hash/lineage mismatch aborts. The geometry and VQA products are unchanged.


## Angular agreement and metric grids (v0.13.4)

Run:

    python tools/validate_release.py --profile angular --split-version v2 --publish
    python reports/generate_reports.py --diagnostic review --split-version v2 --slc-ground-preview

The angular profile is TRAIN only; an explicit `generate_reports.py --diagnostic angular --split test` is available for final verification after decisions are frozen. One record per eligible ship observation, not one per image. No labels are changed. Raw geographic course-minus-heading is independent of raster mapping. Image comparisons use the prior GRD candidate or explicitly withheld SLC hypothesis; no image bearings for other rejected geometry. All missing pairs count separately. Cohort breakdowns are not statistically independent vessels.

Normalize angle A relative to reference H as 180 + wrap(A-H), with wrap in [-180,180). H=180; aligned A near 180; perpendicular near 90/270; reversed near 0/360. Analyze true C-H, image C-H, image M-H and image M-C separately. Absolute circular difference buckets are [0,15), [15,45), [45,75), [75,105), [105,135), [135,165), [165,180]. These exploratory thresholds are not acceptance criteria. Stratify by speed (<0.5, 0.5–2, 2–5, 5–10, >=10 knots), navigation-status groups, product type, orbit direction and absolute AIS-SAR time offset. Missing status/offset is explicit. A low-speed course can be noisy or represent drift/swing; heading is not interchangeable with course. No 180° correction is fitted or applied. Axial agreement is not directed agreement. Numeric rows and plots are local; only fixed aggregate metrics are published.

    reports/angular_analysis/v0.1.0/<fingerprint>/
        observation_angles.parquet
        angular_buckets.csv
        angular_relationships.png
        course_heading_by_speed.png
        summary.json
        manifest.json

Visual review v0.2.0 preserves the prior stratum selection and seed, so identical settings reproduce sample numbering. The grid defaults to 100 m (--grid-m 50 changes it); large chips use a labeled integer multiple to avoid clutter. Grid lines are iso-east/north when a qualified local Jacobian exists, otherwise nominal range/azimuth using positive spacings for crop-offset-compatible images. The latter grid does not identify geographic north. SLC nominal ground range uses slant spacing / sin(incidence angle), valid only as a local flat-sea approximation. The grid can be rotated/skewed in pixel coordinates and may be rectangular on anisotropic native rasters. Unregistered or mismatched chips get no physical grid. All grids are conditional on source crop axes and not independent registration. No image flips, rotation, interpolation of native values, or source changes. A grid is a scale indication, not a true vessel-size measurement.

    reports/geometry_review/v0.2.0/<fingerprint>/
        geometry_review_*.png
        slc_ground_preview_*.png  (optional)
        review_index.csv
        strata_coverage.csv
        render_failures.json
        summary.json
        manifest.json

The optional SLC previews compare original equal-pixel rendering with a physically scaled display using the local flat-sea ground-range and native azimuth spacing. They are not resampled new raster products, orthorectified imagery, calibrated GRD, or accepted SLC bearings. SLC still requires verified chip-to-source swath/burst mapping, axis conventions and independent checks. A later derived square-ground-pixel amplitude product would require a recorded affine/resampling mapping, native phase preserved separately, and transformed annotations. The approximation does not remove SAR layover, shadow, target motion distortion or elevated scattering-center displacement.

Sentinel-1 GRD/SLC definitions: https://documentation.dataspace.copernicus.eu/Data/SentinelMissions/Sentinel1.html ; AIS heading/course definitions: https://www.navcen.uscg.gov/ais-class-a-reports .


## Upstream orientation candidates (v0.13.5)

The published TRAIN angular report has 2,069 direct and 2,681 near-reversed pairs out of 5,965 valid GRD heading/manual pairs (79.6% near either endpoint). Use a fixed preliminary 15° tolerance. Keep original M if circular error <=15°, propose exactly M+180 modulo 360 if reverse error <=15°, otherwise quarantine. AIS heading is the preferred reference but not independent truth. Require recorded absolute AIS-SAR time offset <=120 s; missing time is withheld. Course corroborates when speed >=5 knots, geographic H/C agreement <=15°, and navigation status is not anchored/moored/aground. At >=5 knots, >45° course-heading disagreement or inconsistent anchored/moored/aground status quarantines; smaller or unavailable course agreement does not itself correct heading. These fixed engineering thresholds were selected on prior TRAIN diagnostics, not calibrated against new TEST labels. Source rate of turn is retained but not decoded. Huang et al., Section II-C, document positional interpolation and velocity-based Doppler compensation, not a specified heading/course/speed interpolation policy.

The third enhancement consumes verified Phase 7/8 data and reconstruction, not a prior split. It estimates all geometry without fitting target labels, records proposed directions and quarantine before partition assignment, and writes:

    enhancements/metadata/vessel_orientation/v0.1.0/<fingerprint>/
        orientation_labels.parquet
        image_orientation_eligibility.parquet
        geometry_candidates.parquet
        orientation_review_queue.csv
        scene_diagnostics.json
        adjudication_policy.json
        summary.json
        manifest.json

All proposals are candidate-only. The crop/axis registration issue is unresolved; no automatic directed VQA eligibility. Raw manual direction is withheld in new VQA outputs (v0.3.0), as are the existing AIS directional questions. Other labels remain untouched. Observation-level orientation records and manifest lineage are included in new split inputs v0.2.0. Existing MILP objective unchanged. An approval mechanism and directional VQA activation are future steps after visual review; no silent conversion of candidates into ground truth.

Run the unit and enhancements validation, then review existing v2 TRAIN images using the explicit old v0.1.0 split input directory, for example:

    python tools/validate_release.py --profile unit-tests --publish
    python tools/validate_release.py --profile enhancements --publish
    python reports/generate_reports.py --diagnostic review --input-dir <existing-v2-input-directory> --review-mode reversed
    python reports/generate_reports.py --diagnostic review --input-dir <existing-v2-input-directory> --review-mode quarantine

The new review output is reports/geometry_review/v0.3.0/<fingerprint>/. M* (yellow) is the proposed manual direction; it is absent for quarantined observations. The original M remains visible. The index records original crop coordinates and the exact registration failure category. Nominal metric grids no longer require an absolute center offset: a matching native patch shape suffices for a conditional midpoint-centered range/azimuth grid, labeled as assumed axes. Qualified registered cases retain the fitted EN grid; standalone JPEGs/mismatched or unverified sampling get no physical scale. No image resampling or coordinate correction.

For a fresh partition, use a new named version (v3) instead of deleting frozen artifacts. This starts a new 1,000-second solve, leaves v1/v2 and the verified Phase 2–9 ETL untouched, and avoids destructive cleanup:

    python tools/validate_release.py --profile split-data --split-version v3 --allow-new-split --publish
    python tools/validate_release.py --profile vqa --split-version v3 --publish

The new split exports contain the upstream orientation candidates, but the split objective is unchanged. Keep the old splits as immutable historical evidence. Do not use old VQA products with raw manual direction as finalized training data. New labels remain gated until a documented chip-axis approval policy is implemented.

## Run all report families (v0.15.3)

See [report commands](../reports/README.md). Use `python reports/generate_reports.py --diagnostic all --split-version v5 --per-stratum 2 --slc-ground-preview` for all five families with TRAIN-specific angular and visual reviews. Explicit `--split both` produces separate TRAIN and TEST angular and visual reports, for offline review after policy decisions are frozen.

## Current v0.16 policy

See [directional curation and review](vqa_curation.md), which supersedes historical thresholds and identity omission descriptions above.

## Next geometry feature

See [v0.17 geometry handoff](v017_geometry_handoff.md) for the approved development goals. v0.16.4 previews change display aspect only; no rectified training files exist. The full-corpus conditional angular-pass residual population is 2,875 (140 GRD / 2,735 SLC), plus 305 SLC frame-unverified. This is not verified ground truth. Preserve current geometry gates in v0.16. Review separate position/direction/metric suitability, actual bulk SLC resampling to approximately matched GRD pixel spacing and transformed vectors/points, square centered crops, and source-to-derived hashes in v0.17.
