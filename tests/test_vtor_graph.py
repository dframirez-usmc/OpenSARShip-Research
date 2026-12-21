"""Round-trip, graph conflict, candidate discovery and provenance regressions."""
from pathlib import Path

import pandas as pd
import pytest
import pyarrow.parquet as pq

from opensarship import vtor, vtor_identity as vi, vtor_graph as vg
from opensarship.pipeline import sha256_file
from opensarship.split_exports import digest, read_json, write_json, verify_manifest
from opensarship.vtor_graph_review import build_report, SCHEMA as REPORT_SCHEMA
from test_vtor import fixture
from test_vtor_identity import example


def source_product(tmp_path):
    f = fixture(("2020-01-01T12:00:00Z", "2020-01-01T12:20:00Z", "2020-02-01T12:00:00Z"))
    for i, o in enumerate(f[0]):
        o.update(vessel_candidate_group_id=f"group{i}", ais_mmsi="234567891", ais_imo="9074729")
    f[0][0]["ais_length_m"] = None
    f[0][2]["data_take_group_id"] = "other"
    f[3][2]["data_take_group_id"] = "other"
    f[4].append({"data_take_group_id":"other"})
    t = vtor.build_tables(*f)
    key = {"schema":vtor.SCHEMA,"ground_manifests":{}}
    d = tmp_path / digest(key)
    d.mkdir()
    for name, rows in t.items():
        pq.write_table(vtor.arrow_table(name, rows), d / (name+".parquet"))
    write_json(d/"schema.json",vtor.SPECS)
    write_json(d/"policy.json",vtor.POLICY)
    write_json(d/"summary.json",vtor.summary(t,[]))
    write_json(d/"manifest.json",{"schema":vtor.SCHEMA,"identity":key,"identity_sha256":d.name,
        "counts":{k:len(v) for k,v in t.items()},"files":{p.name:sha256_file(p) for p in d.iterdir()}})
    vtor.verify(d)
    return d


def test_full_graph_roundtrip_report_and_rehashed_corruption(tmp_path):
    d = source_product(tmp_path)
    identity = vi.build(tmp_path, d)
    graph = vg.build(tmp_path, d, identity)
    assert vg.build(tmp_path, d, identity) == graph
    m = vg.verify(graph, d, identity, reconstruct=True)
    g = vg.load_graph(graph)
    s = read_json(graph/"summary.json")
    assert g.number_of_nodes() == s["graph_nodes"] == m["counts"]["nodes"]
    assert g.number_of_edges() == s["graph_edges"]
    assert s["observations"] == s["rasters"] == 3
    assert s["clean_merge_proposals"] == 1 and s["accepted_memberships"] == 0
    assert s["static_cross_group_links"] > 0
    assert all(x["source_id"] != x["target_id"] for x in vg.parquet_rows(graph,"edges"))
    assert len(g.edges(vg.nid("observations","0"))) > 1
    sub = vg.load_graph(graph,node_types={"observations"})
    assert len(sub) == 3 and sub.number_of_edges() < g.number_of_edges()
    assert any(len(sub[a][b]) > 1 for a,b in sub.edges())
    review = build_report(tmp_path, graph)
    verify_manifest(review,REPORT_SCHEMA)
    assert (review/"graph_population.png").is_file()
    assert (review/"identity_temporal_review.png").is_file()
    assert (review/"conditioned_static_support.png").is_file()
    rows = list(vg.parquet_rows(graph,"component_members"))
    rows[0]["proposed_vessel_id"] = "not-a-vessel"
    pq.write_table(vg.arrow("component_members",rows),graph/"component_members.parquet")
    m["files"]["component_members.parquet"] = sha256_file(graph/"component_members.parquet")
    write_json(graph/"manifest.json",m)
    with pytest.raises(ValueError,match="deterministic relation mismatch"):
        vg.verify(graph,d,identity)


def records_example():
    o,s,_,_ = example()
    r=vi.records_from_source(o,s)
    times={}
    for x in r.values():
        t=times.setdefault(x["time_candidate_id"],{"start_utc":x["sar_time"],"end_utc":x["sar_time"],"scene_ids":set()})
        t["start_utc"]=min(t["start_utc"],x["sar_time"])
        t["end_utc"]=max(t["end_utc"],x["sar_time"])
        t["scene_ids"].add(x["scene_id"])
    return r,times


def test_conditioned_partial_blocks_and_no_weak_merges():
    r,times=records_example()
    r["c"]["ais_width_m"]=None
    r["c"]["mt_width_extreme_m"]=None
    pairs,audit=vg.review_pairs(r,times,[])
    edge=next(x for x in pairs if (x["observation_id_a"],x["observation_id_b"])==("a","c"))
    assert "ais_length_m" in edge["conditioned_fields"]
    assert edge["identity_status"]=="unresolved"
    assert not edge["legacy_blocks"]
    # Weak edges alone cannot connect the original candidates.
    comps,members,_=vg.resolve_components(r,pairs)
    assert len(comps)==3
    assert all(x["vessel_candidates"]==1 for x in comps)
    assert any(x["new_pairs"]>0 for x in audit)


def test_historical_mmsi_and_transitive_conflict():
    r,times=records_example()
    p=[vi.compare(r[a],r[b],{"exact_imo"}) for a,b in [("a","e"),("d","e")]]
    pairs,_=vg.review_pairs(r,times,p)
    comps,members,history=vg.resolve_components(r,pairs)
    c=next(x for x in comps if x["vessel_candidates"]==2)
    assert c["status"]=="historical_review"
    assert c["mmsi_history"]=="nonoverlapping_observed"
    assert c["proposed_vessel_id"] is None
    assert len([x for x in history if x["component_id"]==c["component_id"]])==3
    # An unobserved direct contradiction elsewhere in a connected group is
    # still evaluated from all source members, not only the connecting witness.
    r["b"]["imo"]="1234567"
    comps,_,_=vg.resolve_components(r,pairs)
    assert next(x for x in comps if x["vessel_candidates"]==2)["status"]=="contradictory"


def test_temporal_full_span_and_exact_ais_position():
    r,times=records_example()
    r["c"]["ais_time"]=r["a"]["ais_time"]
    r["c"]["ais_position"]=r["a"]["ais_position"]
    pairs,_=vg.review_pairs(r,times,[])
    p=next(x for x in pairs if (x["observation_id_a"],x["observation_id_b"])==("a","c"))
    assert p["exact_position_block"] and p["simultaneous_position_status"]=="exact_agreement"
    # Existing event scene collision is held even though the direct witness differs.
    assert p["temporal_status"]=="combined_scene_conflict"
    times[r["c"]["time_candidate_id"]]["scene_ids"]={"separate"}
    r["c"]["scene_id"]="separate"
    times[r["c"]["time_candidate_id"]]["end_utc"]=r["a"]["sar_time"]+pd.Timedelta(seconds=1201)
    p=vi.compare(r["a"],r["c"],set())
    assert vg.temporal_status(p,r,times)=="combined_span_exceeds_bound"


def test_graph_loader_rejects_orphan_and_duplicate(tmp_path):
    vg.write_rows(tmp_path,"nodes",[vg.node("observations","a")])
    vg.write_rows(tmp_path,"edges",[vg.edge("observations|a","observations|b","X","pairs","1","candidate")])
    with pytest.raises(ValueError,match="Orphan"):vg.load_graph(tmp_path)
    vg.write_rows(tmp_path,"edges",[])
    vg.write_rows(tmp_path,"nodes",[vg.node("observations","a")]*2)
    with pytest.raises(ValueError,match="Duplicate"):vg.load_graph(tmp_path)


def test_conditioned_bound_and_identifier_conflict_audit():
    r,times=records_example()
    # Only one incomplete query; other groups are fully identified. The
    # conflicting IMO group with perfect dimensions must not consume a slot.
    r = {"q":dict(r["a"], imo="9074729", mmsi=None, vessel_candidate_id="q")}
    for i in range(20):
        k=f"c{i:02d}"
        r[k]=dict(r["q"],imo="9074729",mmsi="234567891",vessel_candidate_id=k)
    r["bad"]=dict(r["q"],imo="1234567",mmsi="234567891",vessel_candidate_id="bad")
    known=set()
    edges,audit=vg.conditioned_discovery(r,known)
    assert edges and all("bad" not in e for e in edges)
    selected=[e for e,fields in edges.items() if "ais_length_m" in fields]
    assert len(selected)==vg.POLICY["max_other_groups_per_query_field"]
    a=next(a for a in audit if a["field"]=="ais_length_m")
    assert a["queries"]==a["truncated_queries"]==1
    assert a["compatible_groups_examined"]==len(selected)+1
    assert vg.conditioned_discovery(dict(reversed(list(r.items()))),known)==(edges,audit)


def test_streamed_graph_comparison(tmp_path, monkeypatch):
    monkeypatch.setattr(vg, "BATCH_SIZE", 2)
    rows = [vg.node("observations", str(i)) for i in range(5)]
    for items in ([], rows):
        assert vg.write_rows(tmp_path, "nodes", iter(items)) == len(items)
        vg.check_rows(tmp_path, "nodes", iter(items))
    for changed in (rows[:-1], rows + rows[:1], rows[::-1], [*rows[:-1], dict(rows[-1], source_key=None)]):
        with pytest.raises(ValueError, match="deterministic relation mismatch"):
            vg.check_rows(tmp_path, "nodes", iter(changed))
