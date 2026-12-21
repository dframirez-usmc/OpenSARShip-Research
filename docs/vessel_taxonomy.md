# Independent AIS and MarineTraffic vessel taxonomies

The default supplementary product is taxonomy **0.2.3**, schema `opensarship-source-vessel-labels-v2`. It supersedes the provisional hybrid-first product without changing classification semantics, observation IDs, eligibility or frozen benchmark. Version 0.2.2 uses the width-standardized source reference; the prior 0.2.0 artifact is historical. The earlier v0.1.0 product and policy are historical; use the matching release to read historical artifacts; see [historical hybrid proposal](taxonomy/legacy_hybrid_v1.md). Do not treat a derived classification as an original transmitted code or independently verified ground truth.

## Standards

`taxonomy/source_taxonomies_v2.json` pins the policy and namespaces. Its historical and current AIS codebooks each cover the full byte domain (0–255), using ITU-R M.1371-5 (2014, Table 53) and M.1371-6 (2026, Table 51) respectively. Sources: [2014 ITU recommendation](https://www.itu.int/rec/R-REC-M.1371-5-201402-S/en), [2026 ITU recommendation](https://www.itu.int/rec/R-REC-M.1371-6-202602-I/en), [MarineTraffic grouped type IDs](https://support.marinetraffic.com/en/articles/9552888-what-is-the-significance-of-the-marinetraffic-ship-types), [MarineTraffic AIS/provider summary](https://support.marinetraffic.com/en/articles/9552866-what-is-the-significance-of-the-ais-shiptype-or-vessel-type-number) (both provider articles dated 2026-10-16). Concise descriptions and selected semantic crosswalks are versioned project interpretations of the standards, not a replacement normative specification. Exact historic MarineTraffic numeric IDs have not been established. The provider summary is distinct from the current ITU codebook and does not incorporate all 2026 assignments.

- **AIS:** preserve raw XML text, parsed byte, historic status, historic group and original normalized ETL fields. Preserve original cargo hazard/tow qualifiers as evidence only. Provide historical semantic type and a separately derived modern equivalent code where supported. A reserved historical detail in an informative broad group remains a broad label; e.g. historical 75 → cargo (modern generic 70), never automatically bulk carrier. A literal current lookup is stored only as a diagnostic. Historical activity labels whose modern type is narrower (e.g. code 33) need not have a modern equivalent code.
- **MarineTraffic:** preserve historic text, raw XML and null original numeric ID; map current grouped type IDs only by explicit exact/alias/broader rules, retaining the original detailed leaf. Duplicate published names (High Speed Craft, IDs 23 and 904) retain candidate IDs rather than arbitrarily selecting one. Provider broad summary → grouped name → original detailed type is a documented hierarchy view, not a claim that MarineTraffic publishes these exact parent-child paths for every label. Unmapped nonempty source labels remain available for review. Non-vessel reported objects remain explicit, not silently turned into vessel types.
- Acquisition filenames and standalone JPEG directory labels are retained with image IDs as provenance, not independent votes. The earlier project-defined family comparison is kept only as a diagnostic; current crosswalk disagreements are also measured at the historical code's granularity. Neither suppresses observed labels.

**TODO — regional interpretation:** the base ETL still bounds its normalized AIS code at 0–99. This is deliberate for canonical reference stability. The supplementary parser recovers raw bytes 100–255 without loss and flags 100–199, 200–255 and local assignments 56–57 for investigation. Do not assign meanings until authoritative region/time-specific evidence is available. Missing or generic classification may receive an independent semantic completion, never a reinterpretation of these original codes. Original 0, unassigned/reserved groups, generic Other Type and MT Other/Reserved/unspecified are not informative completed labels. Historical reserved qualifier digits within a meaningful broad class still carry broad evidence.

## Completion policy

1. Preserve informative observed evidence in each source-specific view.
2. For an unavailable source, search the same candidate vessel group. Require accepted identity, no conflict anywhere in the group, and direct matching MMSI or IMO without contradictory known identifiers. Use only original informative peer labels; all such directly matched labels must agree. No majority vote, transitive-only donor, or imputed donor. Propagate stable AIS categories (cargo/tanker/passenger, etc.) rather than voyage-specific operations/cargo qualifiers. Preserve MarineTraffic detailed label only when directly matched donors agree exactly. One donor is allowed as a *candidate*, with explicit donor IDs, match basis, number of data-take groups and acquisition times, not certified identity. Non-vessel and unmapped types are not MT donors.
3. Freeze stage-2 results, then translate from the alternate source if still unavailable. Use explicit semantic ITU/MT crosswalks and broad provider categories where detail is unsupported. MT Bulk Carrier → modern AIS 75 is derived; historical AIS Cargo → MT Cargo (grouped ID 7) does not imply a container ship. Preserve cross-translation input provenance and donor IDs. No circular or repeated cross-source propagation. No invented hazard qualifiers or historic numeric IDs.
4. If no supported mapping, leave unresolved. Never overwrite informative observed labels just to reconcile sources.

The same-vessel leave-one-observation-out diagnostic compares predicted labels against held-out original labels in assessable cases; it is agreement, not independent accuracy. Crosswalk category agreement is descriptive, not a trained model. No statistical imputation, group merging or final hybrid taxonomy is implemented. A future observation-centric reconstruction can use the exported vessel group index, after review. When constructing task datasets, keep candidate vessel groups together and distinguish observed versus completed supervision; the diagnostics use the whole corpus, not a separately held-out experimental evaluation. The full strict acquisition/vessel/content grouping is known to be infeasible for a full-population split; use an explicit experimental policy.

## Run and review

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/build_enhancements.py --offline
```

The script verifies the finalized dataset and prepared checkpoints. It runs taxonomy, observation reconstruction, orientation and omissions without requesting archives. The [VTOR rebuild](v0.19_vtor_consolidation.md) coordinates those stages with preparation and snapshot assembly. `Build_Enhancements.ipynb` is a reader for a historical parity run. Use [the snapshot reader](v0.19_vtor_consolidation.md#read-a-snapshot) to inspect `metadata.class_claims` and `metadata.class_completions` from a current rebuild.

```text
enhancements/metadata/vessel_taxonomy/v0.2.3/
    taxonomy.json
    manifest.json
    summary.json
    source_crosswalk.json
    ais_numeric_distribution.json
    taxonomy_source_observations.csv
    taxonomy_numeric_crosswalk.csv
    review.json
    completion_audit.json
    vessel_group_index.json
    products/<scene_id>.json
```

The product is staged and published under an exclusive lock. Existing output is never overwritten: a byte-identical repeat verifies it; differing contents fail. Policy, source reference and generator hashes accompany the generated-file checksums. The reader validates checksums, counts, unique image IDs and scene/observation associations. Keep user edits outside generated version directories; preserve `enhancements/` independently of reports and outputs. The canonical source reference is not regenerated by this feature.

```python
from opensarship import generate_vessel_taxonomy, load_vessel_taxonomy_labels
path, summary = generate_vessel_taxonomy(REPO_ROOT, offline=True)
df = load_vessel_taxonomy_labels(REPO_ROOT)
# Separate source views; code is semantic modern AIS or looked-up MT grouped ID.
print(df[['observation_id', 'ais_taxonomy_type', 'ais_taxonomy_code',
          'ais_taxonomy_provenance', 'marinetraffic_taxonomy_type',
          'marinetraffic_taxonomy_code', 'marinetraffic_taxonomy_provenance']].head())
```

`taxonomy_source_observations.csv` and `taxonomy_numeric_crosswalk.csv` provide the requested exhaustive numeric audit on the workstation, `completion_audit.json` records all completed fields, `review.json` records unresolved/ambiguous/conflicting/regional cases, and `vessel_group_index.json` provides membership and original-source label variation for future reconstruction. The old source-specific labels remain in the canonical tables; this product is a separate join by `observation_id`. No benchmark target columns change.

## Next research steps

Use the actual full-corpus summary and donor diagnostics to evaluate the policy before revising codebooks. Preserve source-code namespaces and explicit original/derived distinctions. The forthcoming [observation reconstruction](observation_reconstruction.md) will formalize relations and identity evidence; [Sentinel-1 enrichment](sentinel1_enrichment.md) can support historically grounded regional-code investigation. For benchmark use, the full-corpus completion product is descriptive: apply a split-aware donor and inference policy as specified in [research benchmarks](research_benchmarks.md) before using imputed records in evaluation. Rights to republish provider-derived records and codebooks are subject to the [publication review](dataset_publication.md).
