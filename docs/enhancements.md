# Enhancements workspace

Generated files are local and ignored by Git. Run setup_dataset.py first, then build_enhancements.py and experimental_split.py.

- metadata/vessel_taxonomy/: versioned independent AIS and MarineTraffic classifications.
- metadata/observation_reconstruction/: observation graph, static metadata recovery and task masks.
- outputs/: verified ETL, experimental benchmark checkpoints and EDA figures.
- sentinel1/: reserved for future original SAFE scene downloads and derived data.
- tasks/: reserved for future task-specific datasets.

Never add source-derived data or credentials to Git without a rights and security review. Recovered datasets belong in archived/recovered_datasets/, not here.

## Current products

Build enhancements independently of splitting. Metadata includes source taxonomy, observation reconstruction, orientation and omissions; named unsplit inputs are developmental products. See [current scientific policy](current_scientific_policy.md). Future actual SLC ground-plane imagery belongs in versioned `enhancements/imagery/`, with preserved source hashes, image linkage, GSD and transform provenance. No such raster product exists in v0.16.
