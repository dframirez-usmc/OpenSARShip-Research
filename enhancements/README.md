# Enhancements workspace

Generated files are local and ignored by Git. From the repository root, run `python tools/validate_release.py --mode canonical` for complete canonical VTOR, `--catalog-only` for canonical plus enhanced VTOR, or the default enhanced pipeline for unsplit VQA and the final split. Run source setup explicitly only when creation or recovery is needed.

- `vtor/canonical/`: immutable canonical source catalog, complete inventory and original XML.
- `vtor/models/`: exact canonical or enhanced catalog bindings.
- `vtor/snapshots/` and VTOR component directories: independent verified enhancement relations, including omissions, geometry, identity and evidence.
- `metadata/vessel_taxonomy/`: versioned independent AIS and MarineTraffic classifications.
- `metadata/observation_reconstruction/`: observation graph, static metadata recovery and task masks.
- `imagery/`: full ground-plane and compact imagery, masks and debug products.
- `outputs/`: verified internal scientific ETL caches and historical checkpoint state.
- `sentinel1/` and `tasks/`: reserved for future enrichment and task products.

Final VQA and split exports belong under the repository-level `outputs/`. See the [architecture](../docs/v0.20_canonical_vtor.md) and [scientific baseline](../docs/v0.20.3_scientific_baseline.md). Never add source-derived data or credentials to Git without a rights and security review. Recovered datasets belong in archived/recovered_datasets/, not here.
