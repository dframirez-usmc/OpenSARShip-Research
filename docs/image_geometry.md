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
