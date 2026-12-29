# Improvement 6 — Sentinel-1 source-product enrichment

**Status: v0.22.8 implements same-take sibling proposals, original SAFE field-level metadata, and bounded independent native GRD Patch registration candidates.** See the [v0.22 operational guide](v0.22_sentinel1_registration.md). The v0.21.7 metadata-only lookup and offline replay remain available. SAFE field-level sensor metadata and first GRD matching are implemented; v0.22.6 adds bounded SAFE grid interpolation and direct original-GRD OSSDD registration candidates; v0.22.8 adds provisional SLC burst time-grid geometry and independent I/Q matching; calibration, full geometry inversion, validation and chip reconstruction remain pending. See [OSSDD integration](ossdd_integration.md). The existing library parses 87 Sentinel-1 product identifiers and extracts source XML metadata and conditional image sampling geometry. The researcher reported all 87 source products represented by verified metadata sources; full offline rehash and chip geolocation/reconstruction are separate evidence. The v4 metadata component distinguishes complete SLC terminal burst-boundary rows from actual geolocation point review reasons, and v2 GRD registration tests unlabeled native channels independently against source bands.

## Why recover the source products?

SAR measurements depend on acquisition geometry, sampling, sensor processing and radiometry. Cropped visualization images may discard phase, dynamic range, or scale. A direct connection to the original products would support physically meaningful vessel size estimation, reproducible chip generation, metadata recovery, larger contextual detection chips and traceable attribution. It also creates an opportunity for independently generated imagery; it does not automatically resolve rights to inherited annotations or target selection.

## Acquisition strategy

Use the exact canonical `scene_id` as the primary search key (e.g. a full `S1A_IW_GRDH_...` identifier). Do not select simply the nearest image by time or overlap. The product and its processing baseline are distinct from the physical data take. GRD and SLC from the same acquisition are not interchangeable.

| Source | Intended use |
| --- | --- |
| [Copernicus Data Space Ecosystem Sentinel-1 collection](https://dataspace.copernicus.eu/data-collections/copernicus-sentinel-missions/sentinel-1) | Primary authoritative source products |
| [CDSE STAC catalogue](https://documentation.dataspace.copernicus.eu/APIs/STAC.html) | Discover supported product collections, IDs, footprints and asset metadata; inspect collection capabilities before searching |
| [CDSE catalogue/OData APIs](https://dataspace.copernicus.eu/analyse/apis/catalogue-apis) | Exact name lookup and original compressed product download where supported |
| [ASF DAAC Search](https://docs.asf.alaska.edu/asf_search/basics/) | Alternative exact granule lookup and authenticated Earthdata download |
| STAC mirror with documented Sentinel-1 lineage | Fallback only if full product identity, processing history, required assets and terms are verifiable |

Not all STAC collections provide full original SAFE products or all SLC assets. GRD cloud-optimized imagery or RTC backscatter alone may omit original annotations or use a different grid/radiometric convention. Do not substitute an RTC, orthorectified or burst derivative for original GRD/SLC without explicitly labeling it as a different product. Verify provider capabilities at implementation time. [CDSE's original compressed product access](https://dataspace.copernicus.eu/news/2024-5-29-access-original-compressed-zipped-products-within-copernicus-data-space-ecosystem) is a suitable alternative to downloading individual assets. ASF can also retrieve individual SLC bursts for a separate targeted workflow, not as an automatic substitute for a full scene.

## Proposed engineering stages

### 6.1 — Resolve product identities (metadata only)

Read the verified `df_scenes` product list. Query exact names first, then compare platform, mode, processing level/type, polarization, acquisition UTC interval, absolute orbit and data-take identifier. Compare normalized product suffixes, version/processing facility and checksum where available. Preserve query responses, provider granule IDs, returned name, asset URLs with secrets removed, product footprint and lookup timestamp. A different product identifier or reprocessing candidate is not an exact match: record separate candidate and review status rather than silently substitute it. Record missing, multiple, denied, unavailable and exact cases. Limit requests with backoff/cache; no secret tokens in Git or logs.

### 6.2 — Retrieve source metadata before imagery

Start with manifest and available annotations, rather than assuming 87 full scenes must be downloaded immediately. If required metadata is obtainable only inside the complete archive, plan the full acquisition explicitly. Estimate bytes from catalogue asset sizes, display the archive list and request consent before a large download; support resume via verified partial files and provider-approved APIs. Deduplicate by product identity/content digest. Record transfer checksums (publisher checksum if available, local SHA-256 always), archive validation, extraction provenance and processing version. Store independently from the three original required ZIPs in a proposed `enhancements/sentinel1/` cache. Source downloads are optional enrichment, not required for canonical setup.

### 6.3 — Extract acquisition and sensor characteristics

Use the [Sentinel-1 documentation and product specifications](https://sentiwiki.copernicus.eu/web/s1-documents) appropriate to the actual historic SAFE format; do not assume a current EOPF schema is present in an older product. Parse `manifest.safe`, per-polarization/per-swath Level-1 annotation XML, calibration and noise LUTs and measurement asset metadata. For SLC retain swath/burst information and valid sample bounds. Preserve source values and normalized units, per-field source XPath/asset hash, parser version, status and confidence.

| Metadata family | Example attributes and caveats |
| --- | --- |
| Acquisition | Mission/platform, sensing start/stop UTC, pass direction, relative/absolute orbit, mode, polarization, swath/burst, acquisition footprint |
| Sensor | Radar frequency/wavelength if explicitly documented, sampling rates, PRF, range/azimuth spacing, incidence angle, Doppler parameters, orbit state vectors, instrument/processing information |
| Geometry | Rows/columns, geolocation-grid points, pixel/range and azimuth timing, coordinate reference, look direction, local incidence angle and local scale with uncertainty |
| Radiometry | DN/amplitude/power/complex layout, calibration LUTs and noise correction, sigma0/beta0/gamma0 conventions, no-data, dynamic range, processing history |
| Processing | Original identifier, IPF version, facility/date, multilooking, orbit/DEM and resampling inputs if applied, derivation hashes |

No global nominal pixel size should replace local measurement geometry. The [CDSE Sentinel-1 product description](https://documentation.dataspace.copernicus.eu/Data/SentinelMissions/Sentinel1.html) distinguishes GRD ground-range projection from SLC slant-range/azimuth geometry. SLC pixels generally have anisotropic sampling, complex values and local geolocation constraints; range sampling, ground-projected spacing and true resolution are different quantities. Incidence angle is local. Geolocation-grid interpolation or sensor-model inversion must be validated with known control points, not a universal affine assumption.

### 6.4 — Validate observation-to-product geometry

Use original chip center coordinates as candidate pixel anchors; establish origin (0/1-based), axis order, raster orientation, whether coordinates refer to source measurements or a transformed image, crop rounding and actual window. Compare against XML target latitude/longitude where present, and validate with raster control points or unambiguous patch-to-source correlation. Handle dateline, longitude conventions, CRS axis order, swath/burst ambiguity, truncated chips and moving-vessel azimuth displacement. Record coordinate uncertainty and separate AIS position/time from SAR geolocation; do not force pixel registration by using the vessel label as a geometric correction.

### 6.5 — Independently regenerate chips

Pilot a small stratified subset of GRD DV/SV and SLC DV/DH products. Specify fixed physical or pixel windows independently of reported vessel length/width for a controlled geometry benchmark; retain an original-crop baseline for comparison. For SLC retain complex/native values where scientifically appropriate; for GRD preserve native measurement before derived calibration. Define conversion to amplitude/power/dB with explicit handling of zero, negative and no-data samples. Never assume raw TIFF represents calibrated sigma0. Save scientific numerical data losslessly; generate separate display PNGs with versioned, train-fitted or physically fixed contrast policy (no per-target length/label encoding). Record crop offsets, valid region mask, pixel-to-source mapping, interpolation, scaling and content hash. Keep original OpenSARShip files untouched.

## Proposed output and implementation interfaces

- `enhancements/metadata/sentinel1/v0.1.0/products/<scene_id>.json`: exact source identity, provenance, acquisition/sensor metadata and field availability.
- `enhancements/metadata/sentinel1/v0.1.0/observations.*`: local sampling/geometry, geolocation, coordinate-transform status and registration evidence keyed by observation ID.
- `enhancements/metadata/sentinel1/v0.1.0/manifest.json`, `summary.json`, `review.json`: provider and source identities, processing configuration, version and content fingerprints.
- Future independently generated image assets in a separate derived-data workspace (proposed `enhancements/derived/sentinel1/`); all paths are proposed, not created by current setup.
- Shared library entry points for resolve/download/parse/register/chip, thin `scripts/enrich_sentinel1.py` and notebook. Keep network access explicit, auditable and opt-in. Use verified source metadata to investigate regional AIS codes only when authoritative historical region/code definitions are obtained.

## Validation and research experiments

First establish product-match rate across all 87 products and separately across GRD/SLC/mode/polarization. Audit scene/measurement availability, unit conversions, processing baseline, invalid pixels and geolocation residuals in pixels/meters; require positive, plausible local scale with documented method. Choose numerical registration tolerances from a manually checked pilot and predeclare them before full export. Compare reconstructed source chips to original pixels only after aligning representations/radiometric domains. Report native versus rendered information, source-window extent, spatial footprint and cross-polarization registration. No unsupported matches, no silent fallback to nearby acquisition, and no changes to canonical fingerprints. Evaluate dimension baselines with and without known sensor geometry and with fixed-size versus annotation-dependent crops. See [benchmarks](research_benchmarks.md) and [release rights](dataset_publication.md).

References checked 2026-12-07: [CDSE Sentinel-1 access](https://dataspace.copernicus.eu/data-collections/copernicus-sentinel-missions/sentinel-1), [STAC documentation](https://documentation.dataspace.copernicus.eu/APIs/STAC.html), [ASF search keywords](https://docs.asf.alaska.edu/api/keywords/), [ESA product specifications](https://sentiwiki.copernicus.eu/web/s1-documents). Provider APIs and available historical versions must be rechecked when implementing.
