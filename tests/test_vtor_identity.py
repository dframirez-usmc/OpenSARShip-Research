"""Synthetic VTOR candidate discovery and source-dependency tests."""
import json
import pytest
from opensarship import vtor_identity as i


def example():
    obs=[];src=[]
    for k,group,take,scene,date,lat,lon,mmsi,imo,length in [
        ("a","g1","t1","s1","2020-01-01T12:00:00Z",0,179.999,"234567891","9074729",100),
        ("b","g1","t1","s2","2020-01-01T12:00:05Z",0,-179.999,"234567891","9074729",100),
        ("c","g2","t1","s2","2020-01-01T12:00:10Z",0,-179.9995,None,None,101),
        ("d","g1","t2","s3","2020-02-01T12:00:00Z",1,2,"234567892","9074729",100),
        ("e","g3","t3","s4","2020-03-01T12:00:00Z",40,20,"234567893","9074729",100),
    ]:
        xml="x"+k
        obs.append(dict(observation_id=k,xml_record_id=xml,vessel_candidate_id=group,time_candidate_id="q"+take+group,
            data_take_group_id=take,scene_id=scene,product_type="GRD",sar_datetime_utc=date))
        n=dict(ais_mmsi=mmsi,ais_imo=imo,ais_vessel_name="VESSEL TEST",ais_callsign="ABC1",ais_length_m=length,
            ais_width_m=20,mt_length_overall_m=length,mt_width_extreme_m=20,
            mt_gross_tonnage=1000 if k!="a" else None,
            sar_latitude=lat,sar_longitude=lon,ais_latitude=lat,ais_longitude=lon,
            ais_projected_latitude=lat,ais_projected_longitude=lon,ais_datetime_utc=date,
            ais_speed_over_ground_knots=0,ais_course_over_ground_deg=0,ais_true_heading_deg=0,ais_navigation_status_code=1)
        raw={"AISShipInformation/"+f:["1"] for f in i.DYNAMIC_RAW}
        raw["AISShipInformation/Time"]=[date];raw["AISShipInformation/MMSI"]=[mmsi]
        raw["AISShipInformation/Longitude"]=[str(lon)];raw["AISShipInformation/Latitude"]=[str(lat)]
        src.append(dict(observation_id=k,xml_record_id=xml,normalization_json=json.dumps(n),raw_fields_json=json.dumps(raw)))
    vs=[dict(vessel_id=g,status="legacy_identity_candidate") for g in ("g1","g2","g3")]
    legacy=[dict(observation_id_a="a",observation_id_b="b")]
    return obs,src,vs,legacy


def test_discovery_preserves_legacy_and_finds_new_groups():
    o,s,v,p=example();r=i.records_from_source(o,s);t=i.analyze(r,v,p)
    assert i.validate(t,o,v,p)
    edges={(x["observation_id_a"],x["observation_id_b"]):x for x in t["identity_pairs"]}
    assert "legacy_temporal" in edges["a","b"]["blocks"]
    assert "same_take_geography" in edges["a","c"]["blocks"]
    assert "ais_dimensions" in edges["a","c"]["blocks"]
    assert edges["a","c"]["mmsi_state"]=="missing"
    assert edges["a","e"]["imo_state"]=="agree"
    assert edges["a","e"]["mmsi_state"]=="conflict"
    assert not edges["a","e"]["same_take"]
    assert edges["a","b"]["sar_distance_m"]==pytest.approx(222.39,abs=.1)
    assert i.summary(t)["cross_group_pairs"]>0
    assert i.summary(t)["groups_with_multiple_mmsi"]==1
    for name,rows in t.items():
        assert i.arrow(name,rows).schema==i.arrow(name,[]).schema


def test_static_support_excludes_recipient_take():
    o,s,v,p=example();t=i.analyze(i.records_from_source(o,s),v,p)
    z=next(x for x in t["static_support"] if x["observation_id"]=="a" and x["field"]=="mt_gross_tonnage")
    assert not z["observed"] and z["other_take_support"]==1 and z["other_take_value_count"]==1


def test_dynamic_fingerprint_excludes_projection_and_static_fields():
    o,s,_,_=example();raw=json.loads(s[0]["raw_fields_json"]);n=json.loads(s[0]["normalization_json"])
    h,complete=i.dynamic_payload(raw,n)
    assert complete
    raw["AISShipInformation/Projected_Latitude"]=["2"];raw["AISShipInformation/Length"]=["200"]
    assert i.dynamic_payload(raw,n)==(h,True)
    raw["AISShipInformation/Cog"]=["50"]
    assert i.dynamic_payload(raw,n)[0]!=h
    raw.pop("AISShipInformation/Time")
    assert not i.dynamic_payload(raw,n)[1]


def test_geographic_block_20_min_bound_and_missing_values():
    o,s,v,p=example();r=i.records_from_source(o,s)
    r["c"]["sar_time"]=r["a"]["sar_time"]+__import__("pandas").Timedelta(seconds=1206)
    edges,_=i.discover(r,p)
    assert "same_take_geography" not in edges["a","c"]
    assert "ais_dimensions" in edges["a","c"]
    assert i.differences(100,110)==pytest.approx((10,20/210))
    assert i.state(None,"a")=="missing"
    assert i.normalize_text("  VESSEL-TEST ")=="vesseltest"


def test_validate_rejects_group_mismatch():
    o,s,v,p=example();t=i.analyze(i.records_from_source(o,s),v,p)
    t["identity_pairs"][0]["vessel_id_a"]="bad"
    with pytest.raises(ValueError,match="Pair group mismatch"):i.validate(t,o,v,p)


def test_serialized_identity_and_report_roundtrip(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from opensarship.pipeline import sha256_file
    from opensarship.split_exports import digest, write_json, verify_manifest
    from opensarship.vtor_identity_review import build_report, SCHEMA as REPORT_SCHEMA
    o,s,v,p=example()
    # Minimal structural evidence input for this report/serialization test;
    # full structural manifest verification is covered by test_vtor.py.
    parent=tmp_path/"source";parent.mkdir()
    for name,rows in zip(("observations","source_records","vessels","temporal_candidates"),(o,s,v,p)):
        pq.write_table(pa.Table.from_pylist(rows),parent/(name+".parquet"))
    write_json(parent/"manifest.json",{"fixture":True})
    t=i.analyze(i.records_from_source(o,s),v,p)
    key={"structural_manifest":sha256_file(parent/"manifest.json")}
    d=tmp_path/digest(key);d.mkdir()
    for name,rows in t.items():pq.write_table(i.arrow(name,rows),d/(name+".parquet"))
    write_json(d/"schema.json",i.SPECS);write_json(d/"policy.json",i.POLICY);write_json(d/"summary.json",i.summary(t))
    def manifest():
        write_json(d/"manifest.json",{"schema":i.SCHEMA,"identity":key,"identity_sha256":d.name,
            "counts":{k:len(v) for k,v in t.items()},"files":{p.name:sha256_file(p) for p in d.iterdir() if p.name!="manifest.json"}})
    manifest();i.verify(d,parent)
    report=build_report(tmp_path,d,parent)
    verify_manifest(report,REPORT_SCHEMA)
    assert (report/"geographic_consistency.png").is_file()
    assert (report/"dynamic_payloads_per_time.csv").is_file()
    assert (report/"static_support.png").is_file()
    # New hashes cannot hide omitted legacy evidence.
    row=next(x for x in t["identity_pairs"] if "legacy_temporal" in x["blocks"])
    row["blocks"]=";".join(x for x in row["blocks"].split(";") if x!="legacy_temporal")
    pq.write_table(i.arrow("identity_pairs",t["identity_pairs"]),d/"identity_pairs.parquet");manifest()
    with pytest.raises(ValueError,match="Legacy temporal pair"):i.verify(d,parent)


def test_static_support_percentages_no_groupby_attribute_collision():
    import pandas as pd
    from opensarship.vtor_identity_review import static_support_percentages
    support=pd.DataFrame({"field":["length","length","length","width","width"],
        "observed":[True,False,False,True,False],
        "has_other_take":[False,True,False,False,False]})
    observed,potential=static_support_percentages(support)
    assert observed.to_dict()==pytest.approx({"length":100/3,"width":50})
    assert potential.to_dict()==pytest.approx({"length":200/3,"width":50})


def test_equal_measurements_rank_per_query_group_with_lexical_ties():
    # More distinct groups than the cap, two observations per group. The same
    # point has a different set of eligible witnesses for each query group.
    limit = i.POLICY["max_intrinsic_groups_per_record_per_block"]
    records = {f"{g:02d}{suffix}": dict(vessel_candidate_id=g, mmsi=None, imo=None, name=None,
               callsign=None, sar_position=None, ais_length_m=100, ais_width_m=10)
               for g in range(limit+4) for suffix in "ab"}
    edges, counts = i.discover(records, [])
    expected = {tuple(sorted((key, other))) for key in records
                for other in [k for k in sorted(records) if k.endswith("a") and k[:2]!=key[:2]][:limit]}
    assert {p for p, blocks in edges.items() if "ais_dimensions" in blocks} == expected
    assert next(r for r in counts if r["block"] == "ais_dimensions")["truncated_queries"] == len(records)
