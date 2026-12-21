"""Transient VTOR property graph and conservative, auditable resolution proposals.

Parquet is the authoritative storage; NetworkX is a disposable analytical view.
No automatic accepted membership, metadata recovery, or motion estimation.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import combinations, islice, zip_longest
from pathlib import Path
import math
import tempfile
import time
from sys import intern

import networkx as nx

from . import acquisition as acq, vtor, vtor_identity as vi
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, require, read_json, write_json, verify_manifest

VERSION = "v0.1.0"
SCHEMA = "opensarship-vtor-graph-v1"
POLICY = {
    "max_temporal_seconds": 1200,
    "dimension_ratio": 1.10, "tonnage_ratio": 1.15,
    "max_other_groups_per_query_field": 12,
    "conditioned_ranking": "nearest_log_value_then_value_then_observation_id; stop_after_cap_plus_one_groups",
    "max_exact_position_bucket_records": 100,
    "conditioned_queries": "missing_valid_imo_or_mmsi; no_known_identifier_conflict",
    "membership": "review_only", "motion_projection_validation": "deferred_beyond_v0.18",
    "static_support": "original_other_take_evidence_only_no_reconstruction",
}
SPECS = {
    "pair_reviews": ("pair_id:s observation_id_a:s observation_id_b:s vessel_id_a:s vessel_id_b:s "
                     "legacy_blocks:s conditioned_fields:s exact_position_block:b identity_status:s mmsi_state:s imo_state:s "
                     "name_state:s callsign_state:s name_similarity:f ais_type_state:s mt_type_state:s flag_state:s "
                     "same_scene:b same_take:b same_time:b sar_dt_s:f sar_distance_m:f ais_dt_s:f "
                     "ais_distance_m:f simultaneous_position_status:s same_dynamic_payload:b temporal_status:s temporal_disposition:s " +
                     " ".join(f"{f}_relative:f" for f in vi.FIELDS)),
    "blocking_audit": "field:s queries:i compatible_groups_examined:i truncated_queries:i selected_pairs:i new_pairs:i",
    "components": ("component_id:s proposed_vessel_id:s status:s vessel_candidates:i observations:i "
                   "distinct_imo:i distinct_mmsi:i mmsi_history:s repeated_scene:b simultaneous_position_difference:b"),
    "component_members": "vessel_id:s component_id:s proposed_vessel_id:s status:s",
    "historical_mmsi": ("component_id:s mmsi:s first_observed_utc:s last_observed_utc:s "
                        "observations:i unknown_timestamps:i"),
    "static_donors": ("recipient_id:s donor_id:s field:s evidence_id:s component_id:s "
                      "scope:s donor_take_id:s donor_source_hash:s"),
    "nodes": "node_id:s node_type:s source_table:s source_key:s",
    "edges": "source_id:s target_id:s edge_id:s relation:s source_table:s source_key:s status:s",
}
METRIC_KEYS = (
    "graph_nodes", "graph_edges", "observations", "vessel_candidates", "time_candidates",
    "rasters", "pair_reviews", "conditioned_pairs", "new_conditioned_pairs",
    "conditioned_truncated_queries", "exact_position_pairs", "new_exact_position_pairs", "exact_position_skipped_buckets", "identity_components", "multi_group_components",
    "clean_merge_proposals", "historical_review_components", "contradictory_components",
    "unresolved_components", "temporal_review_pairs", "temporal_component_held_pairs", "simultaneous_position_agreements",
    "simultaneous_position_differences", "static_donor_links", "static_missing_supported",
    "static_cross_group_links", "accepted_memberships",
)

# The graph owns references, not copies of large raw XML/raster JSON.
# Every structural row is represented once as a node or as a relationship.
EDGE_TABLES = {"identity_edges", "temporal_candidates", "raster_lineage"}
STRUCTURAL_NODES = tuple(k for k in vtor.SPECS if k not in EDGE_TABLES)
# For each source node, link the declared foreign keys to their target nodes.
LINKS = {
    "vessel_times": [("vessels", "vessel_id", "TIME_OF", "candidate"),
                     ("data_takes", "data_take_group_id", "TIME_IN_TAKE", "candidate")],
    "observations": [("vessels", "vessel_candidate_id", "VESSEL_CANDIDATE", "candidate"),
                     ("vessel_times", "time_candidate_id", "TIME_CANDIDATE", "candidate"),
                     ("source_products", "scene_id", "OBSERVED_IN", "source"),
                     ("source_records", "xml_record_id", "HAS_XML_RECORD", "source")],
    "source_products": [("data_takes", "data_take_group_id", "PRODUCT_IN_TAKE", "source")],
    "vessel_identifiers": [("observations", "observation_id", "ASSERTED_BY", "source"),
                           ("vessels", "vessel_candidate_id", "IDENTIFIER_SUPPORTS_CANDIDATE", "candidate")],
    "vessel_attributes": [("observations", "observation_id", "MEASURED_BY", "source"),
                          ("vessels", "vessel_candidate_id", "ATTRIBUTE_SUPPORTS_CANDIDATE", "candidate")],
    "ais_records": [("observations", "observation_id", "AIS_FOR_OBSERVATION", "source"),
                    ("source_records", "xml_record_id", "AIS_FROM_XML", "source")],
    "position_evidence": [("observations", "observation_id", "POSITION_FOR_OBSERVATION", "source"),
                          ("vessel_times", "time_candidate_id", "POSITION_SUPPORTS_TIME", "candidate"),
                          ("ais_records", "ais_record_id", "POSITION_FROM_AIS", "source")],
    "sar_annotations": [("observations", "observation_id", "ANNOTATION_FOR", "source")],
    "rasters": [("observations", "observation_id", "RASTER_FOR", "source")],
    "raster_attempts": [("observations", "observation_id", "ATTEMPT_FOR", "source"),
                         ("rasters", "native_image_id", "ATTEMPT_NATIVE", "source")],
}


def arrow(name, rows):
    import pyarrow as pa
    types = {"s": pa.string(), "i": pa.int64(), "f": pa.float64(), "b": pa.bool_()}
    schema = pa.schema([(f, types[k]) for f, k in
                        (x.split(":") for x in SPECS[name].split())])
    return pa.Table.from_pylist(rows, schema=schema)


def parquet_rows(directory, name, columns=None):
    import pyarrow.parquet as pq
    for batch in pq.ParquetFile(directory / (name + ".parquet")).iter_batches(columns=columns):
        yield from batch.to_pylist()


def pair_id(a, b):
    return vtor.uid("graph_pair", *sorted((a, b)))


def conditioned_discovery(records, known_pairs):
    """Target partial/unknown identifiers with one-field intrinsic neighborhoods.

    Filter known contradictory identifiers before ranking. Single attributes only
    generate candidates, never establish identity. Cap distinct other groups,
    not observations, and audit truncation. Retain all previous evidence.
    """
    discovered, audit = defaultdict(set), []
    ordered = sorted(records.items())
    for field in vi.FIELDS[:-1]:  # year built is not a dimension or tonnage
        by_value = defaultdict(list)
        for k, r in ordered:
            value = vi.positive(r.get(field))
            if value is not None:
                by_value[value].append(k)
        values = sorted(by_value)
        ratio = POLICY["tonnage_ratio" if field in vi.BLOCKS["mt_tonnage"] else "dimension_ratio"]
        counts, selected = Counter(), set()
        queries = [(v, k) for v in values for k in by_value[v]
                   if records[k]["imo"] is None or records[k]["mmsi"] is None]
        for value, k in progress(queries, desc="VTOR conditioned " + field):
            a = records[k]
            # At least one identifier is missing. Only the other can conflict.
            field_id = "imo" if a["imo"] is not None else "mmsi"
            known = a[field_id]
            counts["queries"] += 1
            lo, hi = bisect_left(values, value / ratio), bisect_right(values, value * ratio)
            right = bisect_left(values, value)
            left = right - 1
            best = {}
            limit = POLICY["max_other_groups_per_query_field"]
            # Visit nearest distinct values first in log-space. Within a
            # value, lexical observation order is deterministic. Stop after
            # the first omitted compatible group, not a quadratic full scan.
            while len(best) <= limit and (left >= lo or right < hi):
                lrank = (abs(math.log(values[left] / value)), values[left]) if left >= lo else (math.inf, math.inf)
                rrank = (abs(math.log(values[right] / value)), values[right]) if right < hi else (math.inf, math.inf)
                if lrank <= rrank:
                    j = left
                    left -= 1
                else:
                    j = right
                    right += 1
                for b_id in by_value[values[j]]:
                    b = records[b_id]
                    group = b["vessel_candidate_id"]
                    if group in best or group == a["vessel_candidate_id"]:
                        continue
                    if known is not None and b[field_id] not in (None, known):
                        continue
                    best[group] = b_id
                    if len(best) > limit:
                        break
            counts["compatible_groups_examined"] += len(best)
            counts["truncated_queries"] += len(best) > limit
            for b_id in list(best.values())[:limit]:
                p = tuple(sorted((k, b_id)))
                discovered[p].add(field)
                selected.add(p)
        audit.append(dict(field=field, queries=counts["queries"],
                          compatible_groups_examined=counts["compatible_groups_examined"],
                          truncated_queries=counts["truncated_queries"],
                          selected_pairs=len(selected), new_pairs=len(selected - known_pairs)))
    return discovered, audit


def simultaneous_status(p):
    if p["ais_dt_s"] != 0 or p["ais_distance_m"] is None:
        return "not_comparable"
    return "exact_agreement" if p["ais_distance_m"] == 0 else "difference_review"


def identity_status(p):
    x, y = p["mmsi_state"], p["imo_state"]
    if y == "conflict" or (x == "conflict" and y != "agree"):
        return "contradictory"
    if x == "conflict":
        return "historical_review"  # same IMO is support, not proof of reassignment
    if "agree" in (x, y):
        return "identifier_supported"
    return "unresolved"


def temporal_status(p, records, times):
    # Evaluate entire two existing Time candidates, not just witness timestamp.
    a, b = (records[p[f"observation_id_{s}"]] for s in ("a", "b"))
    if p["same_time"]:
        return "existing_event"
    if p["sar_dt_s"] is None:
        return "time_unavailable"
    if p["sar_dt_s"] > POLICY["max_temporal_seconds"]:
        return "outside_bound"
    if p["same_scene"] or identity_status(p) in {"contradictory", "historical_review"}:
        return "contradiction_review"
    x, y = (times[r["time_candidate_id"]] for r in (a, b))
    if set(x.get("scene_ids", ())) & set(y.get("scene_ids", ())):
        return "combined_scene_conflict"
    dates = [vtor.timestamp(t[f]) for t in (x, y) for f in ("start_utc", "end_utc")]
    if any(t is None for t in dates):
        return "time_unavailable"
    if (max(dates) - min(dates)).total_seconds() > POLICY["max_temporal_seconds"]:
        return "combined_span_exceeds_bound"
    if simultaneous_status(p) == "difference_review":
        return "position_difference_review"
    if p["same_vessel"] or identity_status(p) == "identifier_supported":
        if p["same_take"] or simultaneous_status(p) == "exact_agreement":
            return "identity_temporal_review"
    if simultaneous_status(p) == "exact_agreement":
        return "simultaneous_position_review"
    if p["same_take"] and "same_take_geography" in p["blocks"].split(";"):
        return "geographic_only_review"
    return "unresolved"


def review_pairs(records, times, prior):
    by_pair = {(p["observation_id_a"], p["observation_id_b"]): p for p in prior}
    require(len(by_pair) == len(prior), "Duplicate input pair")
    known = by_pair.keys()
    conditioned, audit = conditioned_discovery(records, known)
    details = ("name_state", "callsign_state", "name_similarity", "ais_type_state",
               "mt_type_state", "flag_state", *(f"{f}_relative" for f in vi.FIELDS))
    # Independent exact simultaneously reported AIS position discovery. No
    # projection, proximity tolerance, or claim of independent transmissions.
    buckets = defaultdict(list)
    for k, r in sorted(records.items()):
        if r["ais_time"] is not None and r["ais_position"] is not None:
            buckets[(r["ais_time"], r["ais_position"])].append(k)
    exact_position = set()
    skipped = 0
    for ids in buckets.values():
        if len(ids) > POLICY["max_exact_position_bucket_records"]:
            skipped += 1
            continue
        exact_position.update(combinations(ids, 2))
    audit.append(dict(field="exact_ais_time_position", queries=len(buckets), compatible_groups_examined=0,
                      truncated_queries=skipped, selected_pairs=len(exact_position),
                      new_pairs=len(exact_position - known)))
    rows = []
    for a, b in progress(sorted(known | conditioned.keys() | exact_position), desc="VTOR graph pair review"):
        old = by_pair.get((a, b))
        p = old if old is not None else vi.compare(records[a], records[b], set())
        rows.append(dict(pair_id=pair_id(a, b), observation_id_a=a, observation_id_b=b,
                         vessel_id_a=p["vessel_id_a"], vessel_id_b=p["vessel_id_b"],
                         legacy_blocks=p["blocks"], conditioned_fields=";".join(sorted(conditioned.get((a, b), ()))),
                         exact_position_block=(a, b) in exact_position,
                         identity_status=identity_status(p), mmsi_state=p["mmsi_state"], imo_state=p["imo_state"],
                         same_scene=p["same_scene"], same_take=p["same_take"], same_time=p["same_time"],
                         sar_dt_s=p["sar_dt_s"], sar_distance_m=p["sar_distance_m"],
                         ais_dt_s=p["ais_dt_s"], ais_distance_m=p["ais_distance_m"],
                         simultaneous_position_status=simultaneous_status(p),
                         same_dynamic_payload=p["same_dynamic_payload"],
                         temporal_status=temporal_status(p, records, times),
                         **{f: p[f] for f in details}))
    return rows, audit


def resolve_components(records, pairs):
    """Strong-ID connectivity is only a proposal; evaluate *all* members.

    Do not let weak edges bridge groups. Reuse a deterministic existing vessel
    ID in clean merge proposals, and retain every original ID for reconciliation.
    No source membership is changed, no split is inferred automatically.
    """
    groups = defaultdict(list)
    for k, r in sorted(records.items()):
        groups[r["vessel_candidate_id"]].append(r)
    graph = nx.Graph()
    graph.add_nodes_from(sorted(groups))
    for p in pairs:
        if p["identity_status"] in {"identifier_supported", "historical_review"}:
            graph.add_edge(p["vessel_id_a"], p["vessel_id_b"])
    components, members, history = [], [], []
    for gs in sorted((sorted(c) for c in nx.connected_components(graph)), key=lambda g: g[0]):
        cid = vtor.uid("graph_component", *gs)
        rr = [r for g in gs for r in groups[g]]
        imos = {r["imo"] for r in rr if r["imo"] is not None}
        by_mmsi, by_time = defaultdict(list), defaultdict(set)
        for r in rr:
            if r["mmsi"] is not None:
                by_mmsi[r["mmsi"]].append(r)
            if r["ais_time"] is not None and r["ais_position"] is not None:
                by_time[r["ais_time"]].add(r["ais_position"])
        intervals, unknown = [], False
        for m, rows in sorted(by_mmsi.items()):
            ts = sorted(r["sar_time"] for r in rows if r["sar_time"] is not None)
            missing = len(rows) - len(ts)
            unknown |= missing > 0
            if ts:
                intervals.append((ts[0], ts[-1]))
            history.append(dict(component_id=cid, mmsi=m, first_observed_utc=ts[0].isoformat() if ts else None,
                                last_observed_utc=ts[-1].isoformat() if ts else None,
                                observations=len(rows), unknown_timestamps=missing))
        overlap = any(max(a[0], b[0]) <= min(a[1], b[1]) for a, b in combinations(intervals, 2))
        history_state = ("single_or_missing" if len(by_mmsi) <= 1 else "overlapping" if overlap
                         else "incomplete" if unknown else "nonoverlapping_observed")
        repeated_scene = len({r["scene_id"] for r in rr}) < len(rr)
        position_diff = any(len(s) > 1 for s in by_time.values())
        status = ("contradictory" if len(imos) > 1 or repeated_scene or position_diff or overlap
                  else "historical_review" if len(by_mmsi) > 1
                  else "merge_proposal" if len(gs) > 1
                  else "existing_candidate" if imos or by_mmsi else "unresolved")
        survivor = gs[0] if status in {"merge_proposal", "existing_candidate"} else None
        components.append(dict(component_id=cid, proposed_vessel_id=survivor, status=status,
                               vessel_candidates=len(gs), observations=len(rr), distinct_imo=len(imos),
                               distinct_mmsi=len(by_mmsi), mmsi_history=history_state,
                               repeated_scene=repeated_scene, simultaneous_position_difference=position_diff))
        for g in gs:
            members.append(dict(vessel_id=g, component_id=cid, proposed_vessel_id=survivor, status=status))
    return components, members, history


def static_donors(records, members, attributes, source_hashes):
    """Traverse only candidate membership, not arbitrary identity paths."""
    graph = nx.DiGraph()
    component_by_group = {r["vessel_id"]: r for r in members}
    for k, r in sorted(records.items()):
        g = r["vessel_candidate_id"]
        record = component_by_group[g]
        # A contradictory component must not confer new cross-group support.
        target = record["component_id"] if record["status"] == "merge_proposal" else g
        graph.add_edge(("group", target), ("observation", k))
    for k, r in progress(sorted(records.items()), desc="VTOR graph static donor discovery"):
        g = r["vessel_candidate_id"]
        record = component_by_group[g]
        target = record["component_id"] if record["status"] == "merge_proposal" else g
        for _, donor in sorted(graph.successors(("group", target))):
            d = records[donor]
            if d["data_take_group_id"] == r["data_take_group_id"]:
                continue
            for f in vi.STATIC:
                if r.get(f) is None and d.get(f) is not None:
                    yield dict(recipient_id=k, donor_id=donor, field=f, evidence_id=attributes[(donor, f)],
                               component_id=record["component_id"], scope="existing_group" if g == d["vessel_candidate_id"] else "proposed_merge",
                               donor_take_id=d["data_take_group_id"], donor_source_hash=source_hashes[donor])


def nid(table, key):
    return table + "|" + str(key)


def node(table, key):
    return dict(node_id=nid(table, key), node_type=table, source_table=table, source_key=str(key))


def edge(s, t, relation, table, key, status):
    return dict(source_id=s, target_id=t, edge_id=nid(table, key) + "|" + relation,
                relation=relation, source_table=table, source_key=str(key), status=status)


def topology_nodes(product, reviews):
    for table in STRUCTURAL_NODES:
        for r in parquet_rows(product, table, [vtor.KEYS[table]]):
            yield node(table, r[vtor.KEYS[table]])
    for r in parquet_rows(reviews, "components", ["component_id"]):
        yield node("components", r["component_id"])


def topology_edges(product, reviews):
    for table, links in LINKS.items():
        fields = list(dict.fromkeys([vtor.KEYS[table]] + [f for _, f, _, _ in links]))
        for row in parquet_rows(product, table, fields):
            key = row[vtor.KEYS[table]]
            for target, field, role, status in links:
                if row[field] is not None:
                    yield edge(nid(table, key), nid(target, row[field]), role, table, key, status)
    for row in parquet_rows(product, "eligibility", ["decision_id", "entity_type", "entity_id"]):
        key = row["decision_id"]
        table = {"observation": "observations", "raster": "rasters"}[row["entity_type"]]
        yield edge(nid("eligibility", key), nid(table, row["entity_id"]), "ELIGIBILITY_OF", "eligibility", key, "source")
    for table, role in (("identity_edges", "LEGACY_IDENTITY"), ("temporal_candidates", "LEGACY_TEMPORAL")):
        for row in parquet_rows(product, table, ["edge_id", "observation_id_a", "observation_id_b"]):
            yield edge(nid("observations", row["observation_id_a"]), nid("observations", row["observation_id_b"]),
                       role, table, row["edge_id"], "candidate")
    for row in parquet_rows(product, "raster_lineage", ["child_raster_id", "parent_raster_id", "relation"]):
        a, b = row["child_raster_id"], row["parent_raster_id"]
        yield edge(nid("rasters", a), nid("rasters", b), row["relation"], "raster_lineage", vtor.uid("lineage", a, b), "source")
    fields = ["observation_id_a", "observation_id_b", "pair_id", "identity_status", "temporal_status", "temporal_disposition"]
    for row in parquet_rows(reviews, "pair_reviews", fields):
        yield edge(nid("observations", row["observation_id_a"]), nid("observations", row["observation_id_b"]),
                   "IDENTITY_REVIEW", "pair_reviews", row["pair_id"], row["identity_status"])
        # Retain contradictory and unresolved temporal evidence; no new event assignment.
        if row["temporal_status"] not in {"outside_bound", "time_unavailable"}:
            yield edge(nid("observations", row["observation_id_a"]), nid("observations", row["observation_id_b"]),
                       "TEMPORAL_REVIEW", "pair_reviews", row["pair_id"],
                       "component_review_required" if row["temporal_disposition"] == "component_review_required" else row["temporal_status"])
    for row in parquet_rows(reviews, "component_members"):
        yield edge(nid("vessels", row["vessel_id"]), nid("components", row["component_id"]),
                   "COMPONENT_REVIEW", "component_members", row["vessel_id"], row["status"])
    for row in parquet_rows(reviews, "static_donors", ["recipient_id", "evidence_id", "scope"]):
        yield edge(nid("observations", row["recipient_id"]), nid("vessel_attributes", row["evidence_id"]),
                   "POTENTIAL_STATIC_DONOR", "static_donors",
                   vtor.uid("static_donor", row["recipient_id"], row["evidence_id"]), row["scope"])


def load_graph(directory, *, node_types=None):
    """Reconstruct full or induced typed subgraph; preserve parallel edge IDs.

    Use verified products. A subset excludes edges with endpoints outside it.
    Node/edge attributes are source pointers; values remain in typed Parquet.
    """
    directory = Path(directory)
    g = nx.MultiDiGraph()
    for row in parquet_rows(directory, "nodes"):
        key = row.pop("node_id")
        if node_types is not None and row["node_type"] not in node_types:
            continue
        require(key not in g, "Duplicate graph node")
        row["node_type"] = intern(row["node_type"])
        row["source_table"] = intern(row["source_table"])
        g.add_node(key, **row)
    for row in parquet_rows(directory, "edges"):
        a, b, key = (row.pop(f) for f in ("source_id", "target_id", "edge_id"))
        if node_types is not None and (a not in g or b not in g):
            continue
        require(a in g and b in g and not g.has_edge(a, b, key), "Orphan or duplicate graph edge")
        for f in ("relation", "source_table", "status"):
            row[f] = intern(row[f])
        g.add_edge(a, b, key=key, **row)
    return g


BATCH_SIZE = 32768


def batches(name, rows):
    stream = iter(rows)
    while chunk := list(islice(stream, BATCH_SIZE)):
        yield arrow(name, chunk)


def write_rows(stage, name, rows):
    import pyarrow.parquet as pq
    count = 0
    with pq.ParquetWriter(stage/(name+".parquet"), arrow(name, []).schema, compression="zstd") as writer:
        for table in batches(name, rows):
            writer.write_table(table)
            count += table.num_rows
    return count


def check_rows(directory, name, expected):
    """Compare every typed value in order without decoding stored rows into Python dicts."""
    import pyarrow.parquet as pq
    with pq.ParquetFile(directory/(name+".parquet")) as source:
        actual = source.iter_batches(batch_size=BATCH_SIZE)
        for batch, table in zip_longest(actual, batches(name, expected)):
            require(batch is not None and table is not None and batch.equals(table.to_batches()[0]),
                    "Graph deterministic relation mismatch: " + name)


def source_context(product, identity_product):
    o=list(parquet_rows(product, "observations"))
    s=list(parquet_rows(product, "source_records"))
    records = vi.records_from_source(o, s)
    times = vtor.index(list(parquet_rows(product, "vessel_times",
                        ["vessel_time_id", "start_utc", "end_utc"])), "vessel_time_id")
    for r in records.values():
        times[r["time_candidate_id"]].setdefault("scene_ids", set()).add(r["scene_id"])
    # Read only the fields consumed by review, not the entire wide pair payload.
    cols = ["observation_id_a", "observation_id_b", "vessel_id_a", "vessel_id_b",
            "blocks", "mmsi_state", "imo_state", "same_scene", "same_take", "same_time",
            "same_vessel", "sar_dt_s", "sar_distance_m", "ais_dt_s", "ais_distance_m", "same_dynamic_payload",
            "name_state", "callsign_state", "name_similarity", "ais_type_state", "mt_type_state", "flag_state",
            *(f"{f}_relative" for f in vi.FIELDS)]
    prior = list(parquet_rows(identity_product, "identity_pairs", cols))
    attributes = {(r["observation_id"], r["field"]): r["evidence_id"] for r in
                  parquet_rows(product, "vessel_attributes", ["observation_id", "field", "evidence_id"])}
    source_hashes = {r["observation_id"]: r["parsed_sha256"] for r in s}
    return records, times, prior, attributes, source_hashes


def analytical_tables(product, identity_product):
    records, times, prior, attributes, source_hashes = source_context(product, identity_product)
    pairs, audit = review_pairs(records, times, prior)
    del prior
    components, members, history = resolve_components(records, pairs)
    member_status = {m["vessel_id"]: m["status"] for m in members}
    for p in pairs:
        if p["temporal_status"] == "existing_event":
            p["temporal_disposition"] = "existing_event"
        elif p["temporal_status"] in {"identity_temporal_review", "simultaneous_position_review", "geographic_only_review"}:
            held = any(member_status[p[f"vessel_id_{side}"]] in {"contradictory", "historical_review"} for side in ("a", "b"))
            p["temporal_disposition"] = "component_review_required" if held else "candidate_review"
        else:
            p["temporal_disposition"] = "not_proposed"
    return {"pair_reviews": pairs, "blocking_audit": audit, "components": components,
            "component_members": members, "historical_mmsi": history,
            "static_donors": static_donors(records, members, attributes, source_hashes)}


def metrics(directory, counts):
    nodes = Counter(r["node_type"] for r in parquet_rows(directory, "nodes", ["node_type"]))
    pairs = Counter()
    for p in parquet_rows(directory, "pair_reviews", ["conditioned_fields", "legacy_blocks", "exact_position_block", "temporal_status", "temporal_disposition", "simultaneous_position_status"]):
        pairs["conditioned"] += bool(p["conditioned_fields"])
        pairs["new"] += bool(p["conditioned_fields"]) and not p["legacy_blocks"]
        pairs["exact_position"] += p["exact_position_block"]
        pairs["new_exact_position"] += p["exact_position_block"] and not p["legacy_blocks"]
        pairs[p["temporal_status"]] += 1
        pairs["disposition_" + p["temporal_disposition"]] += 1
        pairs[p["simultaneous_position_status"]] += 1
    comps = Counter()
    for r in parquet_rows(directory, "components", ["status", "vessel_candidates"]):
        comps[r["status"]] += 1
        comps["multi_group"] += r["vessel_candidates"] > 1
    donors = set()
    cross = 0
    for r in parquet_rows(directory, "static_donors", ["recipient_id", "field", "scope"]):
        donors.add((r["recipient_id"], r["field"]))
        cross += r["scope"] == "proposed_merge"
    result = dict(graph_nodes=counts["nodes"], graph_edges=counts["edges"], observations=nodes["observations"],
                  vessel_candidates=nodes["vessels"], time_candidates=nodes["vessel_times"], rasters=nodes["rasters"],
                  pair_reviews=counts["pair_reviews"], conditioned_pairs=pairs["conditioned"], new_conditioned_pairs=pairs["new"],
                  conditioned_truncated_queries=sum(r["truncated_queries"] for r in parquet_rows(directory, "blocking_audit") if r["field"] != "exact_ais_time_position"),
                  exact_position_pairs=pairs["exact_position"], new_exact_position_pairs=pairs["new_exact_position"],
                  exact_position_skipped_buckets=sum(r["truncated_queries"] for r in parquet_rows(directory, "blocking_audit") if r["field"] == "exact_ais_time_position"),
                  identity_components=counts["components"], multi_group_components=comps["multi_group"],
                  clean_merge_proposals=comps["merge_proposal"], historical_review_components=comps["historical_review"],
                  contradictory_components=comps["contradictory"], unresolved_components=comps["unresolved"],
                  temporal_review_pairs=pairs["disposition_candidate_review"], temporal_component_held_pairs=pairs["disposition_component_review_required"],
                  simultaneous_position_agreements=pairs["exact_agreement"], simultaneous_position_differences=pairs["difference_review"],
                  static_donor_links=counts["static_donors"], static_missing_supported=len(donors), static_cross_group_links=cross,
                  accepted_memberships=0)
    require(set(result) == set(METRIC_KEYS), "Graph metrics mismatch")
    return result


@vtor.verified_once(SCHEMA)
def verify(directory, product, identity_product, *, reconstruct=False):
    """Verify parent lineage, schemas, full topology and analytical consistency.

    Compare regenerated deterministic rows by streaming; no reliance on hashes
    alone for scientific decisions or coverage. Optionally load the full graph.
    """
    import pyarrow.parquet as pq
    directory, product, identity_product = map(Path, (directory, product, identity_product))
    m = verify_manifest(directory, SCHEMA)
    require(m["identity"]["structural_manifest"] == sha256_file(product / "manifest.json")
            and m["identity"]["identity_manifest"] == sha256_file(identity_product / "manifest.json"), "Graph parent mismatch")
    require(set(m["files"]) == {f"{k}.parquet" for k in SPECS} | {"schema.json", "policy.json", "summary.json"}, "Graph file set mismatch")
    require(read_json(directory / "schema.json") == SPECS and read_json(directory / "policy.json") == POLICY, "Graph schema/policy mismatch")
    require(set(m["counts"]) == set(SPECS), "Graph relation counts mismatch")
    for name in SPECS:
        pf = pq.ParquetFile(directory / (name + ".parquet"))
        require(pf.schema_arrow == arrow(name, []).schema and pf.metadata.num_rows == m["counts"][name], "Graph relation schema/count mismatch: " + name)
    # Recompute analyses in validation, including candidate conditioning and
    # transitive conflict checks. This deliberately trades compute for auditability.
    for name, rows in analytical_tables(product, identity_product).items():
        check_rows(directory, name, rows)
    check_rows(directory, "nodes", topology_nodes(product, directory))
    check_rows(directory, "edges", topology_edges(product, directory))
    require(metrics(directory, m["counts"]) == read_json(directory / "summary.json"), "Graph summary mismatch")
    if reconstruct:
        start = time.perf_counter()
        g = load_graph(directory)
        require(g.number_of_nodes() == m["counts"]["nodes"] and g.number_of_edges() == m["counts"]["edges"], "Graph reconstruction count mismatch")
        print(f"VTOR NetworkX reconstruction: {g.number_of_nodes():,} nodes, {g.number_of_edges():,} edges in {time.perf_counter()-start:.2f}s", flush=True)
    return m


def build(root, product, identity_product):
    import pyarrow
    root, product, identity_product = Path(root).resolve(), Path(product), Path(identity_product)
    vtor.verify(product)
    vi.verify(identity_product, product)
    identity = dict(schema=SCHEMA, version=VERSION, policy=POLICY,
                    structural_manifest=sha256_file(product / "manifest.json"),
                    identity_manifest=sha256_file(identity_product / "manifest.json"),
                    generator=sha256_file(Path(__file__)), networkx=nx.__version__, pyarrow=pyarrow.__version__)
    parent = acq.filesystem_path(root / "enhancements/metadata/vtor_graph" / VERSION)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / digest(identity)
    if dest.exists():
        verify(dest, product, identity_product)
        return dest
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp) / dest.name
        stage.mkdir()
        counts = {}
        for name, rows in analytical_tables(product, identity_product).items():
            counts[name] = write_rows(stage, name, rows)
        del rows
        counts["nodes"] = write_rows(stage, "nodes", topology_nodes(product, stage))
        counts["edges"] = write_rows(stage, "edges", topology_edges(product, stage))
        write_json(stage / "schema.json", SPECS)
        write_json(stage / "policy.json", POLICY)
        write_json(stage / "summary.json", metrics(stage, counts))
        write_json(stage / "manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                                                counts=counts, files={p.name: sha256_file(p) for p in sorted(stage.iterdir())}))
        print("Replaying graph analysis and topology for verification", flush=True)
        verify(stage, product, identity_product)
        acq.publish_directory(stage, dest)
    print("VTOR graph product:", dest, flush=True)
    return dest
