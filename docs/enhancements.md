# Enhancements workspace

Generated files are local and ignored by Git. Run setup_dataset.py first, then build_enhancements.py and experimental_split.py.

- metadata/vessel_taxonomy/: versioned independent AIS and MarineTraffic classifications.
- metadata/observation_reconstruction/: observation graph, static metadata recovery and task masks.
- outputs/: verified ETL, experimental benchmark checkpoints and EDA figures.
- sentinel1/: reserved for future original SAFE scene downloads and derived data.
- tasks/: reserved for future task-specific datasets.

Never add source-derived data or credentials to Git without a rights and security review. Recovered datasets belong in archived/recovered_datasets/, not here.
