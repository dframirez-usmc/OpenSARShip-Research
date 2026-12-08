> Historical guide for v0.11.1 or earlier. The commands and paths below describe that release, not the current workflow. See [v0.12.0 migration]( ../layout_migration.md).

# Vessel taxonomy harmonization (codebase v0.9.0)

The initial taxonomy policy is independently versioned as **0.1.0**, with JSON schema v1. It is a provisional research crosswalk, not an official ship classification standard or verified ground truth. It is separate from the canonical source corpus and existing benchmark taxonomy, so the approved scientific reference and frozen split remain unchanged.

## Standards and design

* [ITU-R M.1371](https://www.itu.int/rec/R-REC-m.1371/en) and [USCG AIS static message guidance](https://www.navcen.uscg.gov/ais-class-a-reports): preserve the dataset-era AIS code and category. AIS broadcasts are reported metadata; USCG's [Vessel Information Verification Service](https://navcen.uscg.gov/ais-vivs-home) explicitly checks broadcast/registry discrepancies. Use the OpenSARShip appendix's historical interpretation, not an automatic retrospective migration to a newer standard. Cargo/tanker qualifier digits and towing code 32 are separate reporting attributes, not visual subtypes.
* [MarineTraffic detailed vessel types](https://support.marinetraffic.com/en/articles/9552888-what-is-the-significance-of-the-marinetraffic-ship-types): source for fine-grained vessel-type vocabulary. Current provider IDs are not assigned retrospectively to historic data. See also [AIS shiptype numbers](https://support.marinetraffic.com/en/articles/9552866-what-is-the-significance-of-the-ais-shiptype-or-vessel-type-number) and [market/size categories](https://support.marinetraffic.com/en/articles/9552918-how-does-marinetraffic-categorise-commercial-market-and-commercial-size-class).
* [IMO ship-type definitions](https://www.imo.org/en/ourwork/safety/pages/regulationsdefault.aspx): design and regulatory distinctions; explicitly no universal vessel-type definitions. The project does not certify regulatory compliance.
* [FAO ISSCFV](https://www.fao.org/statistics/methods-and-standards/fishery-and-aquaculture/en): distinguish capture fishing from fishery-support vessels, including fish carriers. Do not infer fishing method from the generic label Fishing.
* [EMSA CISE AIS crosswalk](https://emsa.europa.eu/cise-documentation/cise-data-model-1.5.3/model/guidelines/AIS-Message-5_687507198.html): useful precedent for explicit mappings between source vocabularies.

Three possible research views are retained: (1) source AIS family, coarse and standardized; (2) source MarineTraffic path, finer but reported and sometimes generic/ambiguous; (3) harmonized candidate based on compatibility of metadata families. Filename and directory annotations are evidence, not independent votes. Use the third view for cross-source analysis while retaining the first two for sensitivity studies. No lookup to live AIS/MarineTraffic records, credentials, vessel registry matching, or new third-party per-vessel assertions is performed.

The policy defines 12 functional families, with optional type and subtype descendants. Cargo -> Bulk carrier -> Ore carrier is an example; Cargo and hazardous-cargo labels stop at Cargo. Broad AIS 33 supports marine works but not a hopper dredger subtype. High-speed and wing-in-ground are orthogonal reported forms, not mutually exclusive functions. Non-ship reports (navigation aids, aircraft, platforms) remain explicit object kinds, not vessel classes. Generic/unknown, multi-role and ambiguous labels can remain unresolved. For a combination carrier, AIS may supply a compatible broad family but the combination label cannot independently justify a finer type. For a tug/offshore service disagreement, retain both paths and abstain rather than decide whether role or design is correct. Heavy-load and heavy-lift labels share a parent but keep different leaf identifiers. Some groupings (e.g. dry-bulk commodity carrier labels) are project research groupings, not assertions of precise IMO design definitions.

Resolution: `metadata_family_agreement`, `ais_family_only`, `marinetraffic_family_only`, `conflict_review`, `unmapped_review`, `unresolved`, `form_only`, `non_ship_reported`. Informative AIS/MT family disagreements or code/group inconsistencies withhold the harmonized path. Same-family agreement does not corroborate detailed type or subtype independently; those remain MarineTraffic-reported candidates. Missing/unmapped evidence and annotation disagreements are recorded, not silently deleted. Filename-only labels never assign a preferred family. This is an observation-level crosswalk, not a propagation of identities between observations. The policy does not remove physical samples or modify experimental eligibility/split assignment. `ground_truth_verified` is always false.

## Versioned inputs and historical coverage

`docs/taxonomy/vessel_taxonomy_v1.json` holds stable path IDs, node parents, explicit source label mappings, historical AIS code lookup, references, and policy. `observed_label_profile.json` is a report-based replay of the earlier approved full filename audit (15,697 observations; 119,485 images). It includes source support, AIS/MT pairs and preliminary resolution counts. The report does not contain original raw numeric AIS codes; no numeric codes were imputed. Actual label generation checks the numeric codes in the verified compiled ETL and may differ if a code/group inconsistency is detected. The report is not an approved label reference and is not used to assign labels.

## Generate labels

After `setup_data.py` succeeds, run:

```bash
python scripts/harmonize_taxonomy.py --offline
```

The same public API is used in `notebooks/Harmonize_Vessel_Taxonomy.ipynb`:

```python
from opensarship import generate_vessel_taxonomy, load_vessel_taxonomy_labels
path, summary = generate_vessel_taxonomy(REPO_ROOT, offline=True)
labels = load_vessel_taxonomy_labels(REPO_ROOT)
```

The generator first invokes normal preparation (including full archive and canonical file hash verification and approved scientific-reference comparison). Existing compatible ETL is reused. It reads verified phase-7 compiled observation and image tables; no image decode or independent metadata ETL is needed for the enrichment itself. v0.8.0 -> v0.9.0 inventory code changes only affect logging. A narrowly pinned old/new exact hash transition allows reuse when every other receipt field, ancestor hash and dependency version matches; other changes require normal rebuild. No checkpoint receipt is rewritten. Fresh runs have the simplified logs.

The export groups one record per observation into one JSON per Sentinel-1 product (87 products, 15,697 observations expected). All 119,485 physical image associations, including quality-excluded files, are represented by grouped image IDs. Keep each source's original parsed label, raw XML type text, normalized numeric AIS code, patch label, per-representation filename and standalone directory labels. Original physical filename spelling is also recoverable via the pinned preparation manifest and compiled relative-path/image-ID mapping. The output stores hierarchy path, stable family/type/subtype IDs, reported form, source-specific paths, resolution status, reasons, and explicit non-ground-truth flag. An unresolved label is JSON null, not a synthetic vessel type. No source XML, images or reference files are changed.

```text
labels/metadata/vessel_taxonomy/v0.1.0/
    taxonomy.json
    products/<scene_id>.json
    summary.json
    source_crosswalk.json
    ais_mt_crosswalk.json
    review.json
    manifest.json
```

`manifest.json` records counts, hashes of every generated data file, canonical JSON hashes of the policy and approved reference, the source scientific fingerprints, and the normalized-text generator hash. No absolute paths or volatile timestamps enter the label product. Publication is staged, with an exclusive output lock; repeat execution verifies byte equality and leaves the existing product untouched. If files differ, fail rather than overwrite. Changes to the label policy or generator that affect the published product require a new taxonomy version or an explicit user-reviewed archive/removal of generated output before recreation. The loader checks the published manifest, reference identity, scene IDs, unique observation/image associations, and counts; this is integrity checking, not a digital signature. Preserve user edits outside the generated version directory. Interrupted label export can leave `.write_lock` and `.stage-*` inside the taxonomy directory; verify no writer remains before manual cleanup. Back up `labels/` independently of `reports/` and `outputs/`.

## Use in research

Join the loader's `taxonomy_*` fields by stable observation ID with `validate='one_to_one'`. Keep the source fields in the compiled frame. Select a task-specific policy explicitly (e.g. only `metadata_family_agreement`, or include `marinetraffic_family_only` with provenance). Do not assume all records are eligible for a predictive task. Respect existing single-pixel and other benchmark eligibility and split groups. No automatic substitution of taxonomy labels in the existing benchmark is implemented. Future taxonomy revisions and task-specific label generation should add a new version, not modify the canonical source reference.
