# OpenSARShip research development instructions

- Treat accepted v0.11.1 canonical reference and original archive hashes as immutable. Do not update a reference to silence a validation failure.
- Only setup_dataset may modify or publish dataset/. Use private staging and preserve prior datasets under archived/recovered_datasets/. Downstream workflows fail closed on source integrity failure.
- Use enhancements/ for generated metadata, ETL, experimental products and future Sentinel-1 assets. Keep operational reports separately; never commit datasets, credentials or generated artifacts.
- Keep AIS and MarineTraffic source classifications and measurements independent; preserve original values, donor provenance and uncertainty. Do not imply label agreement is independent truth.
- Preserve exact frozen TEST IDs and verify constraints. Never reoptimize silently when a prior approved lock exists. Keep all image views of an observation in its split.
- Use shared library implementations for CLI and notebook entry points. Add synthetic regression tests and documentation; run pytest and compileall. Local full-corpus acceptance is separate from CI.
- Version software, scientific references, metadata schemas and benchmark policies independently. New research features increment the minor software version; v1.0.0 requires all intended acceptance gates.
- Do not modify main without explicit authorization; use a feature branch and review.
