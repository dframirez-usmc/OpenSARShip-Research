# Enhancements workspace

Generated files are local and ignored by Git. Run setup_dataset.py first, then build_enhancements.py and experimental_split.py.

- metadata/vessel_taxonomy/: versioned independent AIS and MarineTraffic classifications.
- metadata/observation_reconstruction/: observation graph, static metadata recovery and task masks.
- outputs/: verified ETL, experimental benchmark checkpoints and EDA figures.
- sentinel1/: reserved for future original SAFE scene downloads and derived data.
- tasks/: reserved for future task-specific datasets.

Never add source-derived data or credentials to Git without a rights and security review. Recovered datasets belong in archived/recovered_datasets/, not here.

## Current products

Build enhancements independently of splitting. Metadata includes source taxonomy, observation reconstruction, orientation and omissions; named unsplit inputs are developmental products. See [current scientific policy](current_scientific_policy.md). v0.17 implements versioned ground-plane SLC imagery in `enhancements/imagery/`, with source hashes, image linkage, sampling and transform provenance. The adaptive real-pixel chipped product uses internal path `slc_ground_plane_chipped/v0.4.0/<fingerprint>/`. Optional directional-recovery evidence is under `reports/directional_recovery/v0.3.0/<fingerprint>/`. The [final decision register](v0.17_scientific_decision_register.md) defines accepted candidate geometry and deferred production VQA integration. Neither derived imagery nor reports are automatically golden.
