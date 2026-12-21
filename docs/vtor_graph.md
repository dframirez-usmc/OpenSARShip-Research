# v0.18.2 — VTOR graph modeling and evidence-based vessel entity resolution

This guide describes a standalone v0.18 component. For the integrated v0.19 workflow, use the [offline rebuild](v0.19_vtor_consolidation.md#rebuild-from-the-golden-dataset) and [current snapshot inventory](vtor_schema.md). The standalone commands below have different input requirements.

## Architecture

D24/D25 (researcher-approved revision): retain the typed, manifest-verified Parquet data model as the authoritative scientific catalog; use a transient Python NetworkX MultiDiGraph. No Neo4j, Docker, separate database, raster duplication, or pickle. Graph topology is serialized as typed nodes and relationships referencing source table/key; source attributes remain in the verified structural and identity catalogs. The full graph is reconstructed for validation; analysts can load induced node-type subgraphs. All 17 structural relations are represented as nodes or relationships. Identity pair reviews keep original v0.18.1 blocks and add separately traceable evidence. Other v0.18.1 aggregate tables remain accessible through their parent product, not redundantly represented as graph nodes.

The graph distinguishes source assertions, provisional legacy links, candidate evidence, identifier contradictions, historical review, unresolved hypotheses, and potential donors. Candidate links are not equivalence assertions. Accepted/rejected adjudications will require explicit scientific review; no such decisions are manufactured in v0.18.2. The accepted membership count remains zero. The clean-component survivor is a **proposed** existing internal ID, selected lexicographically for determinism; membership records preserve every original ID. No change to source group IDs or accepted membership. Persistent reconciliation across revised source snapshots, explicit acceptance/rejection and component splitting are follow-on adjudication work.

## Scientific analyses

- D17: condition intrinsic discovery on absent valid IMO or MMSI. Examine available positive individual AIS/MT dimensions and tonnage within the prior 1.10/1.15 ratio bounds. Exclude known pair-level identifier contradictions from this additional block only (existing contradictory evidence remains); rank by log-distance, value, and observation ID. Select at most 12 distinct *other* groups per query/field. Counts of compatible groups examined stop at the first omitted group; truncated queries identify incomplete search. Union all prior candidates. Single-attribute similarity does not establish identity. Exact simultaneous reported AIS timestamp/position independently generates candidates (buckets over 100 records skipped and audited). Coincident coordinates are not proof of common vessel or independent transmission.
- D18–D19, D27: connect groups only via shared valid identifier witnesses, including same-IMO historical MMSI conflicts for review. Examine all component members, not just direct edges. Multiple IMO values, overlapping observed MMSI intervals, repeated scene or different exact reported AIS positions at one timestamp trigger conservative conflict review (not verified physical impossibility). Multiple MMSIs without overlap require historical review; missing timestamps prevent chronology claims. Intrinsic-only edges cannot bridge identity components. Non-generated pairs remain unexamined.
- D20–D21, D28: separately assess existing Time associations and prospective cross-Time witnesses. Require full combined SAR time span <=1200 s and no repeated scenes for review; distinguish identifier-supported, simultaneous AIS-position, and geographic-only candidates. Temporal witnesses attached to a contradictory or historical-review component are also held for component review. A temporal candidate is not an accepted Time merge; no chaining, source projection, trajectory, accepted position or COG/SOG reliability inference. Actual geographic uncertainty is not calibrated; exact AIS coordinate differences are review flags.
- D22/D29: traverse existing candidate memberships and clean proposed group components to find missing normalized static attributes with original other-take observations. Scope distinguishes original group vs proposed merge. Source evidence IDs, parsed-source hashes and donor data-takes are retained. Duplicated hashes/takes are not independent measurements; no donated value is applied and no existing donor eligibility policy is relaxed.
- D23/D31: dedicated kinematic validation is beyond the **entire v0.18 series**.

## Build and review

From the existing editable environment (install the added NetworkX dependency):

    python -m pip install -e ".[parquet,dev]"
    python scripts/build_vtor_graph.py --enhancement-version unsplit_v1
    python reports/generate_reports.py --diagnostic vtor-graph --enhancement-version unsplit_v1
    python tools/validate_release.py --profile vtor-graph --enhancement-version unsplit_v1 --publish --yes

Graph: `enhancements/metadata/vtor_graph/v0.1.0/<fingerprint>/`. Local report: `reports/vtor_graph/v0.1.0/<fingerprint>/`.
Parent structural and identity manifests are pinned; existing matching products are reused, not regenerated destructively. Typed tables and manifests are reread and analytical/topology relations recomputed against the parent sources. The validation profile reloads the full MultiDiGraph and checks exact node/edge counts; elapsed graph load time stays in the local receipt. Memory/computational feasibility requires workstation evaluation; no full-corpus memory benchmark yet. Node/edge data are lightweight source pointers, not nested source metadata.

Example (replace path with the printed verified graph product):

    from opensarship.vtor_graph import load_graph, nid
    G = load_graph(graph_product, node_types={"observations", "vessels", "components"})
    # Graph edges are directed; predecessor/successor queries have distinct semantics.
    # G.nodes, G.edges(keys=True, data=True), G.successors(nid("observations", observation_id))

Review priorities:
1. Graph accounting and exact source conservation: node_population.csv, relationship_population.csv, graph_population.png.
2. Identity/temporal review: candidate_identity_counts.csv, component_history_counts.csv, component_size_counts.csv, temporal_review_counts.csv, identity_temporal_review.png. Inspect original pair evidence before considering a proposed merge.
3. Conditioned blocking and static evidence: conditioned_blocking_audit.csv, static_donor_links.csv, static_support_counts.csv, conditioned_static_support.png. Counts overlap by field/scope; evidence links are not recovered measurements.

Only allowlisted counts/digests are published. No raw source IDs, coordinates, vessel metadata, graph payloads or local paths are public validation evidence. No golden, raster, split or VQA updates.
