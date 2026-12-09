# Offline geographic-to-image geometry enhancement (v0.13.2)

**Candidate-only, local acceptance pending.** No Sentinel-1 product, orbit or image downloads. The existing split inputs contain normalized SAR center pixel/geodetic coordinates, scene-corner metadata, sampling spacings and raster dimensions. Availability and actual coordinate consistency are measured, not assumed. Original acquisition XML is retained in Phase 4 (df_acquisition_xml); if the current controls fail, inspect the retained XML for native geolocation grid/tie-point data before deciding on external annotation-only recovery.

## Method and scientific assumptions

The author-provided Center_x/Center_y and Center_latitude/Center_longitude are *candidate* correspondences, not independent surveyed GCPs. For each observation, gather unique nearby centers in its same exact product, excluding the target center and duplicate pixel coordinates. Convert latitude/longitude to WGS84 ECEF at sea level, then local east/north coordinates. Fit a local affine Jacobian with up to 24 neighbors within 30 km. Refuse extrapolation outside the convex hull. Compute the held-out center residual, analytical leave-one-out residuals of neighbors, scale/orthogonality consistency with nominal native spacing (conditional ground projection for SLC), and directional stability comparing 12-neighbor and full fits. Require agreement with the local derivative of a coarse bilinear corner model. Resolve its corner ordering among eight swaps/flips using only pixel/latitude/longitude correspondences and a minimum score margin. These scene corners are a cross-check, not a claim of precise geolocation. Thresholds are explicit preliminary engineering gates, not empirically validated precision requirements.

For J = d(east,north)/d(x,y) and true bearing b, solve J d = (sin b, cos b). Image bearing is atan2(dx,-dy) modulo 360, clockwise from raster up. This accounts for reflection, rotation and anisotropy; no use of AIS course, heading, speed or manual bow in fitting or choosing geometry. Control coordinates from both partitions are permitted for this candidate sensor calibration; no target labels are used to calibrate geometry. The center positions originate from the dataset authors and may have registration/selection dependencies; do not claim independent absolute geolocation validation.

Only GRD candidates passing the gates receive candidate bearings. SLC is withheld even when local fits pass, because original swath/burst and chip-to-source mapping are not established. Shape/extent agreement for eligible Patch_Uint8 is a necessary, not sufficient, indication that the source pixel frame is preserved. Candidate bearings are therefore **not published as VQA labels**. Train-only manual bow/heading residuals (directed and axial) are diagnostic; no target-label-driven fitting or test-set calibration. North_Direction agreement is reported without assuming its meaning or automatically selecting a convention.

## Execution

    python tools/validate_release.py --profile geometry --split-version v2 --publish

or without GitHub publication:

    python scripts/audit_image_geometry.py --split-version v2

Outputs:

    enhancements/metadata/image_geometry/v0.1.0/<identity-sha256>/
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

    python scripts/inspect_image_geometry.py --split-version v2

The default is TRAIN, seed 42, one random distinct observation per populated stratum, three image rows per PNG. Strata use product code (GRDH/SLC/etc.), product polarization mode, resolved image polarization (or native multiband), patch representation, actual decoded file format, orbit pass, source dataset and geometry tier (GRD candidate, SLC withheld fit, other rejected). Empty combinations are not fabricated. The stratum CSV records actual available/selected/rendered populations. This is a diagnostic sample, not an unbiased corpus estimate. To increase coverage or narrow the review:

    python scripts/inspect_image_geometry.py --split-version v2 --per-stratum 3 --seed 43
    python scripts/inspect_image_geometry.py --split-version v2 --candidates-only
    python scripts/inspect_image_geometry.py --split-version v2 --split test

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
