"""Vessel-centered incremental view. Synthetic products only."""
import argparse
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from opensarship import vtor, vtor_graph as vg, vtor_identity as vi
from opensarship import vtor_associations as ledger, vtor_evidence as ev, vtor_vessel as vv
from opensarship import vtor_vessel_review as review
from opensarship.diagnostic_cli import add_diagnostic_arguments
from opensarship.pipeline import sha256_file
from opensarship.split_exports import digest, read_json, write_json, verify_manifest
from opensarship.vtor_queries import Catalog
from test_vtor import fixture


def make_parents(root, f=None, derived=()):
    f = f or fixture()
    t = vtor.build_tables(*f, derived=derived)
    ident = dict(schema=vtor.SCHEMA, ground_manifests={x[0]:x[2] for x in derived}, synthetic=digest(f))
    d = root/digest(ident)
    d.mkdir()
    for name, rows in t.items():
        pq.write_table(vtor.arrow_table(name, rows), d/(name+".parquet"))
    write_json(d/"schema.json", vtor.SPECS)
    write_json(d/"policy.json", vtor.POLICY)
    write_json(d/"summary.json", vtor.summary(t, derived))
    write_json(d/"manifest.json", dict(schema=vtor.SCHEMA, identity=ident, identity_sha256=d.name,
        counts={k:len(v) for k,v in t.items()}, files={p.name:sha256_file(p) for p in d.iterdir()}))
    i = vi.build(root, d)
    return vv.Parents(d, i, vg.build(root, d, i))


def example():
    f = fixture()
    for i, o in enumerate(f[0]):
        o.update(ais_datetime_utc="2020-01-01T12:00:10Z", ais_length_m=111, mt_length_overall_m=111,
                 sar_manual_length_m=98+12*i, match_distance_error_m=105-12*i, ais_draught_raw=55,
                 ais_rate_of_turn_raw=0, ais_position_accuracy_code=0, center_x=8, center_y=17)
        raw = json.loads(f[2][i]["raw_fields_json"])
        raw.update({ev.SAR+tag:[str(val)] for tag,val in
                    (("UpperLeft_x", 18), ("LowerRight_x", -2), ("UpperLeft_y", 37), ("LowerRight_y", -3))})
        raw[ev.SAR+("SlantRangeTime" if i else "Slant_Range_Time")] = ["6020"]
        if i == 0:
            raw["ChipNoise/Interference"] = ["0"]
            raw["ChipNoise/Multi_ship"] = ["1"]
        f[2][i].update(raw_fields_json=json.dumps(raw), xml_record_ordinal=i)
        f[7][i].update(image_format="PNG", native_dtype="uint8")
    return f


def test_evidence_graph_queries_and_local_report(tmp_path, monkeypatch):
    parents = make_parents(tmp_path, example())
    original = parents.fingerprints()
    d = vv.build(tmp_path, parents)
    assert vv.build(tmp_path, parents) == d
    assert original == parents.fingerprints()
    m = vv.verify(d, tmp_path, parents, reconstruct=True)
    for name in ("review_history", "patch_neighbors", "metadata_sections"):
        assert m["counts"][name] == 0
        assert pq.read_schema(d/(name+".parquet")) == vv.schema(name)
    c = Catalog(d, parents)
    df = c.targets(scope="candidate")
    assert len(df) == 2 and df.event_id.nunique() == df.encounter_id.nunique() == 1
    assert df.omitted.sum() == 1 and c.targets(scope="accepted").empty
    event, vessel = df.event_id[0], df.vessel_id[0]
    assert len(c.vessel_history(vessel, scope="candidate")) == 2
    assert c.vessel_history(vessel, scope="accepted").empty
    compare = c.event_comparison(event, scope="candidate")
    assert compare.manual_length_m.tolist() == [98, 110] and compare.ais_length_m.eq(111).all()
    assert compare.ais_minus_sar_s.tolist() == [10, -1190]
    assert compare.distance_error_m.tolist() == [105, 93]
    assert c.read("ais_records").payload_sha256.nunique() == 1
    assert c.read("sar_details").slant_range_time_raw.eq(6020).all()
    assert c.read("sar_details").manual_width_m.isna().all()
    a, b = c.read("patches").to_dict("records")
    assert a["negative_bounds"] and a["reordered"] and a["multi_ship"] and not a["interference"]
    assert b["interference_status"] == "block_absent" and not b["noise_block"]
    assert c.source_evidence("0")["mt_snapshots"].retrieval_utc.isna().all()
    assert c.raster_ancestry("r1").origin_x_px.tolist() == [-2]
    assert c.read("raster_assets").storage_format.eq("PNG").all()
    assert "pair_id" in c.unresolved_associations() and "vessel_id" in c.identity_conflicts()
    with pytest.raises(ValueError, match="scope"):
        c.targets(scope="all")
    small = vv.load_graph(d, parents, node_types={"observations","vessel_times"}, check=True)
    x, y = vg.nid("observations", "0"), vg.nid("vessel_times", event)
    assert len(small[x][y]) == 2
    small[x][y][next(iter(small[x][y]))]["source_key"] = "wrong"
    with pytest.raises(ValueError, match="provenance"):
        vv.check_topology(small, d, parents, {"observations","vessel_times"})
    report = review.build_report(tmp_path, d, parents)
    verify_manifest(report, review.SCHEMA)
    assert (report/"population_conservation.csv").is_file() and len(list(report.glob("*.png"))) == 3
    monkeypatch.setattr(vv, "resolve", lambda *args: parents)
    result = review.validate(tmp_path, "unsplit_v1")
    assert result["metrics"]["vtor_vessel_accepted_memberships"] == 0
    assert result["local"]["runtime_seconds"] > 0
    assert all(isinstance(v, int) for v in result["metrics"].values())


def test_stale_and_rehashed_products(tmp_path):
    parents = make_parents(tmp_path)
    d = vv.build(tmp_path, parents)
    data = d/"patches.parquet"
    m = read_json(d/"manifest.json")
    t = pq.read_table(data).to_pylist()
    t[0]["observation_id"] = "orphan"
    pq.write_table(vv.pa.Table.from_pylist(t, schema=vv.schema("patches")), data)
    with pytest.raises(ValueError, match="hash mismatch"):
        vv.verify(d, tmp_path, parents)
    m["files"][data.name] = sha256_file(data)
    write_json(d/"manifest.json", m)
    with pytest.raises(ValueError, match="evidence mismatch"):
        vv.verify(d, tmp_path, parents)
    with (parents.graph/"manifest.json").open("a") as fp:
        fp.write(" ")
    with pytest.raises(ValueError, match="Stale"):
        vv.verify(d, tmp_path, parents)


def test_new_encoding_and_derived_raster_conserve_hierarchy(tmp_path):
    f = example()
    base = vtor.build_tables(*f)
    f[1].append(dict(f[1][0], image_id="j", image_representation="Standalone_Uint8",
                     source_image_id="r0", source_image_link_status="metadata_supported_candidate"))
    f[7].append(dict(f[7][0], image_id="j", image_format="JPEG"))
    f[9].append(dict(f[9][0], image_id="j"))
    z = dict(image_id="r1", observation_id="1", source_sha256="a"*64, representation="Patch",
             status="candidate", raster="full.tif", mask="mask.tif", derived_sha256="b"*64,
             mask_sha256="c"*64, output_shape=[40,20], interpolation="bilinear", radiometry="stored scalar")
    held = dict(image_id="r1", observation_id="1", source_sha256="a"*64, representation="Patch",
                status="withheld", reason="margin")
    parents = make_parents(tmp_path, f, [("ground_plane_full","full","f",[z]),
                                        ("ground_plane_compact","compact","c",[held])])
    d = vv.build(tmp_path, parents)
    c = Catalog(d, parents)
    for name in ("vessels", "vessel_times", "observations"):
        assert c.read(name)[vtor.KEYS[name]].tolist() == [r[vtor.KEYS[name]] for r in base[name]]
    assert len(c.read("raster_assets")) == 4
    assert c.raster_ancestry("j").status.iloc[0] == "candidate"
    assert c.raster_ancestry("j").registration.iloc[0] == "standalone_unverified"
    chain = c.raster_ancestry(vtor.uid("raster", "f", "r1", "raster"))
    assert chain.raster_id.iloc[1] == "r1" and chain.footprint.iloc[0] == "mask"
    assert chain.interpolation.iloc[0] == "bilinear"
    assert c.source_evidence("1")["raster_attempts"].status.tolist() == ["candidate", "withheld"]


def test_lineage_multiple_parents_and_cycles():
    rasters = {"x":dict(kind="derived",native_image_id="a"),"a":dict(kind="native"),"b":dict(kind="native")}
    links = [dict(child_raster_id="x",parent_raster_id=k) for k in ("a","b")]
    ev.validate_lineage(rasters, links)
    with pytest.raises(ValueError, match="cycle"):
        ev.validate_lineage(rasters, links+[dict(child_raster_id="a",parent_raster_id="x")])


def test_product_occurrences_and_ambiguous_document():
    doc = dict(dataset="test", scene_id="s", relative_path="d/Metadata.xml", xml_source_sha256="a"*64,
               xml_parsed_sha256="b"*64, parsed_acquisition_xml=(
                   '<Metadata><Abstracted_Metadata><attrib name="PRODUCT" value="s"/>'
                   '<Orbit_State_Vectors/><Band_A><attrib name="polarization" value="VV"/></Band_A>'
                   '</Abstracted_Metadata><tie-point-grids><latitude/></tie-point-grids></Metadata>'))
    scene = dict(scene_id="s", metadata_json='{"metadata_mission":"S1A"}')
    tables = ev.product_evidence(scene, [doc, dict(doc, relative_path="e/Metadata.xml")])
    assert tables["product_details"][0]["xml_status"] == "ambiguous"
    assert len(tables["product_documents"]) == 2 and len(tables["metadata_sections"]) == 6
    assert tables["product_bands"][0]["polarization"] == "VV"
    assert ev.product_evidence(scene, [])["product_details"][0]["xml_status"] == "missing"
    assert ev.scalar({"a":["inf"]},"a") == (None,"invalid")
    assert ev.scalar({"a":["0"],"b":["1"]},"a","b") == (None,"alias_conflict")
    assert ev.scalar({"a":["1","1"]},"a") == (None,"repeated")
    assert ev.scalar({"a":["2"]},"a",flag=True) == (None,"invalid")


@pytest.mark.parametrize("seconds", [1199,1200,1201])
def test_full_event_bound(seconds):
    start = vtor.timestamp("2020-01-01T00:00:00Z")
    import pandas as pd
    group = [dict(scene_id=str(i), data_take_group_id="t", sar_datetime_utc=str(start+pd.Timedelta(seconds=i)))
             for i in (0,600,seconds)]
    if seconds > 1200:
        with pytest.raises(ValueError, match="span"):
            ledger.check_event(group,"t")
    else:
        ledger.check_event(group,"t")
    with pytest.raises(ValueError, match="Repeated"):
        ledger.check_event([group[0], group[0]],"t")
    with pytest.raises(ValueError, match="Missing"):
        ledger.check_event([group[0], dict(group[1], sar_datetime_utc=None)],"t")
    with pytest.raises(ValueError, match="take"):
        ledger.check_event(group,"other")


@pytest.mark.parametrize("relation", list(ledger.ENDPOINTS))
def test_explicit_adjudication_and_reversal(relation):
    obs = {"o":dict(data_take_group_id="t")}
    events = {k:dict(data_take_group_id="t") for k in ("e","f")}
    vessels = {"v":{}, "w":{}}
    def replay(rows, auth=True):
        return ledger.replay(rows, obs, events, vessels, authorize=auth)
    start, a, b = {"TARGET_EVENT":("o","e","f"), "EVENT_ENCOUNTER":("e",ledger.encounter("e"),ledger.encounter("f")),
                   "ENCOUNTER_VESSEL":(ledger.encounter("e"),"v","w")}[relation]
    def row(target, state, prior=None):
        return ledger.decision(relation, start, target, "synthetic", "test", "review",
            status=state, method="manual", reviewer="reviewer", decided_utc="2026-01-01T00:00:01Z",
            supersedes=prior["decision_id"] if prior else None)
    first = row(a,"candidate")
    ok = row(a,"accepted",first)
    with pytest.raises(ValueError, match="authorization"):
        replay([first,ok], False)
    assert replay([first,ok])[0]["status"] == "accepted"
    with pytest.raises(ValueError, match="Competing|singleton"):
        replay([first,ok,row(b,"accepted")])
    retired = row(a,"superseded",ok)
    assert not replay([first,ok,retired])
    if relation != "EVENT_ENCOUNTER":
        assert len(replay([first,row(b,"candidate")])) == 2
        assert replay([first,ok,retired,row(b,"accepted")])[0]["parent_id"] == b
    assert replay([first,row(a,"rejected",first)])[0]["status"] == "rejected"
    with pytest.raises(ValueError, match="Stale"):
        replay([first,ok,row(a,"rejected",first)])


def test_vessel_entry_points(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
    try:
        from validate_release import make_plan
        plan = make_plan("vtor-vessel", tmp_path, enhancement_version="unsplit_v1")
        assert [s["name"] for s in plan] == ["pip-check","pytest","compile","vtor-vessel-evidence"]
        assert plan[-1]["argv"][-1] == "unsplit_v1"
    finally:
        sys.path.pop(0)
    parser = argparse.ArgumentParser()
    add_diagnostic_arguments(parser)
    assert parser.parse_args(["--diagnostic","vtor-vessel"]).diagnostic == "vtor-vessel"


def test_append_only_review_and_layer_access(tmp_path):
    parents = make_parents(tmp_path, example())
    c = Catalog(vv.build(tmp_path, parents), parents)
    assert "block" in c.read("identity.blocking_audit")
    assert "field" in c.read("graph.blocking_audit")
    tables = c.source_evidence("0")
    assert tables["raster_assets"].raster_id.tolist() == ["r0"]
    assert tables["raster_bands"].channel_index.tolist() == [0]
    before = tables["associations"].iloc[0]

    def decide(prior, status, key="0"):
        return ledger.decision("TARGET_EVENT", "0", before.parent_id, "observations", key,
                               "synthetic test", status=status, reviewer="fixture", method="manual",
                               decided_utc="2026-01-01T00:00:00Z", supersedes=prior)
    reject = decide(before.decision_id, "rejected")
    earlier, _ = c.review_snapshot([reject])
    path = tmp_path/"ledger.parquet"
    pq.write_table(earlier, path)
    later, active = c.review_snapshot([decide(reject["decision_id"], "superseded")], history=pq.read_table(path))
    assert later.num_rows == 2 and earlier.num_rows == 1
    assert before.association_id not in active["association_id"].to_pylist()
    assert c.read("review_history").empty and c.targets(scope="accepted").empty
    with pytest.raises(ValueError, match="Unresolved review evidence"):
        c.review_snapshot([decide(before.decision_id, "rejected", "missing")])
    with pytest.raises(ValueError, match="authorization"):
        c.review_snapshot([decide(before.decision_id, "accepted")])


def test_missing_or_different_patch_does_not_register():
    f = example()
    t = vtor.build_tables(*f)
    patch = ev.target_evidence(t["source_records"][0], t["observations"][0], t["ais_records"][0])["patches"]
    for shape in (None, (22, 40)):
        asset = ev.asset(t["rasters"][0], patch, {}, {}, shape)
        assert asset["registration"] == "shape_unverified" and asset["origin_x_px"] is None


def test_resolve_only_matching_parent_chain(tmp_path, monkeypatch):
    from opensarship import preparation, omitted_observations, split_exports
    root = tmp_path
    version = "unsplit_v1"
    monkeypatch.setattr(preparation, "require_finalized_dataset", lambda root: "test")
    monkeypatch.setattr(preparation, "REFERENCE", "reference")
    (root/"reference").write_bytes(b"test")
    monkeypatch.setattr(vv, "_verify_checkpoint", lambda cfg, n: {"checkpoint_sha256": str(n)})
    monkeypatch.setattr(omitted_observations, "load_omissions", lambda root, cfg: (root, None, None))
    (root/"manifest.json").write_bytes(b"{}")
    omission = sha256_file(root/"manifest.json")
    def stub(name, meta):
        d = root/"enhancements"/name/digest(meta)
        d.mkdir(parents=True)
        write_json(d/"manifest.json", dict(schema=split_exports.SCHEMA, identity=meta,
                                            identity_sha256=d.name, files={}))
        return d, sha256_file(d/"manifest.json")
    _, inputs = stub("vqa_inputs/"+version, dict(omissions_manifest_sha256=omission,
        enhancement_version=version, phase_checkpoints={str(i):str(i) for i in (7,8,9)}))
    s, sh = stub("metadata/vtor/"+vtor.VERSION, dict(policy=vtor.POLICY, omissions_manifest=omission,
        unsplit_manifest=inputs, enhancement_version=version, reference_sha256=sha256_file(root/"reference"),
        phase_checkpoints={str(i):str(i) for i in (2,4,6,7,8)}, ground_manifests={}))
    i, ih = stub("metadata/vtor_identity/"+vi.VERSION, dict(policy=vi.POLICY, structural_manifest=sh))
    meta = dict(policy=vg.POLICY, structural_manifest=sh, identity_manifest=ih)
    g, gh = stub("metadata/vtor_graph/"+vg.VERSION, meta)
    resolved = vv.resolve(root)
    # On Windows the resolver intentionally uses extended-length paths.
    # Compare directory identity and manifest hashes, independent of path spelling.
    for actual, expected in zip((resolved.structural, resolved.identity, resolved.graph), (s, i, g)):
        assert actual.samefile(vv.acq.filesystem_path(expected))
    assert resolved.fingerprints() == {"structural": sh, "identity": ih, "graph": gh}
    stub("metadata/vtor_graph/"+vg.VERSION, dict(meta, variant=2))
    with pytest.raises(ValueError, match="found 2"):
        vv.resolve(root)
    with pytest.raises(ValueError, match="found 0"):
        vv.resolve(root, "unsplit_v2")
