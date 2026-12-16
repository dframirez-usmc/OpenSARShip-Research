"""Synthetic source conservation and temporal association regressions."""
import json
import pytest
from opensarship.vtor import build_tables, validate, arrow_table, SPECS, summary, uid

def fixture(times=("2020-01-01T12:00:00Z","2020-01-01T12:20:00Z")):
    obs=[];images=[];raw=[];scenes=[];chars=[];oo=[];oi=[]
    for i,time in enumerate(times):
        k=str(i);scene="s"+k;xml="x"+k;image="r"+k
        obs.append(dict(observation_id=k,scene_id=scene,xml_record_id=xml,data_take_group_id="take",
            canonical_observation_id="event",vessel_candidate_group_id="group",product_type="GRD" if i==0 else "SLC",
            sar_datetime_utc=time,flag_has_identity_evidence=True,identity_mmsi="123",ais_mmsi="123",
            ais_length_m=100+i,ais_true_heading_deg=0.0,ais_message_id=1,sar_latitude=30.0,sar_longitude=40.0))
        raw.append(dict(xml_record_id=xml,scene_id=scene,dataset="OpenSARShip-1",
            raw_fields_json=json.dumps({"AISShipInformation/Msgid":["1"],"AISShipInformation/True_Head":["0"]})))
        scenes.append(dict(scene_id=scene,data_take_group_id="take",product_type=obs[-1]["product_type"]))
        images.append(dict(image_id=image,observation_id=k,source_image_id=image,dataset="OpenSARShip-1",
            relative_path=scene+"/r.tif",image_representation="Patch",file_sha256="a"*64,resolved_polarization="VV"))
        chars.append(dict(image_id=image,observation_id=k,image_width_px=20,image_height_px=40,image_channel_count=1))
        oo.append(dict(observation_id=k,flag_observation_omitted=i==1,omission_reasons=["review"] if i==1 else []))
        oi.append(dict(image_id=image,observation_id=k,flag_image_omitted=i==1,omission_reasons=["review"] if i==1 else []))
    return obs,images,raw,scenes,[{"data_take_group_id":"take"}],[],[],chars,oo,oi

def test_structural_conservation_and_boundary():
    t=build_tables(*fixture())
    assert len(t["vessels"])==len(t["vessel_times"])==1
    assert t["vessel_times"][0]["span_seconds"]==1200
    assert t["vessel_times"][0]["latitude"] is None
    assert all(x["accepted_vessel_id"] is None for x in t["observations"])
    assert len(t["ais_records"])==2 and t["ais_records"][0]["heading_deg"]==0
    assert t["ais_records"][0]["payload_sha256"]==t["ais_records"][1]["payload_sha256"]
    assert t["ais_records"][0]["ais_record_id"]!=t["ais_records"][1]["ais_record_id"]
    assert t["temporal_candidates"][0]["within_upper_bound"] is True
    assert summary(t,[])["omitted_observations"]==1
    assert summary(t,[])["native_rasters"]==2
    for name,records in t.items():
        assert arrow_table(name,records).num_rows==len(records)
        assert arrow_table(name,[]).schema==arrow_table(name,records).schema

def test_no_temporal_chaining():
    t=build_tables(*fixture(("2020-01-01T12:00:00Z","2020-01-01T12:15:00Z","2020-01-01T12:30:00Z")))
    assert len(t["vessel_times"])==3
    assert sum(x["within_upper_bound"] is True for x in t["temporal_candidates"])==2

def test_missing_timestamp_not_promoted():
    t=build_tables(*fixture((None,"2020-01-01T12:00:00Z")))
    assert len(t["vessel_times"])==2
    assert t["temporal_candidates"][0]["within_upper_bound"] is None

def test_partial_identity_and_conflict_are_preserved():
    f=fixture();f[0][1].update(identity_mmsi=None,identity_imo="another",flag_identity_conflict=True)
    t=build_tables(*f)
    assert t["vessels"][0]["status"]=="conflicting_legacy_component"
    assert not t["temporal_candidates"][0]["same_mmsi"]
    assert len(t["observations"])==2

def test_orphan_coverage_rejected():
    f=fixture();f[-1].pop()
    with pytest.raises(ValueError,match="coverage"):
        build_tables(*f)

def test_derived_lineage_and_debug():
    z=dict(image_id="r1",observation_id="1",source_sha256="a"*64",representation="Patch",
        status="candidate",raster="rasters/full.tif",mask="rasters/full_mask.tif",
        derived_sha256="b"*64,mask_sha256="c"*64,output_shape=[40,20])
    debug=dict(z,status="withheld",reason="review",debug_raster="rasters/debug.tif",
        debug_mask="rasters/debug_mask.tif",debug_sha256="d"*64,debug_mask_sha256="e"*64,
        debug_output_shape=[30,20])
    for k in ("raster","mask","derived_sha256","mask_sha256"):debug.pop(k)
    t=build_tables(*fixture(),derived=[("ground_plane_full","full","f",[z]),("ground_plane_compact","compact","c",[debug])])
    assert len(t["rasters"])==4 and len(t["raster_attempts"])==2
    assert next(x for x in t["rasters"] if x["kind"].endswith("debug"))["eligible"] is False
    t["raster_lineage"][-1]["parent_raster_id"]="r0"
    with pytest.raises(ValueError,match="lineage"):validate(t)


def test_persisted_manifest_rechecks_relations(tmp_path):
    import pyarrow.parquet as pq
    from opensarship.vtor import SCHEMA, POLICY, verify
    from opensarship.split_exports import digest, write_json
    from opensarship.pipeline import sha256_file
    t=build_tables(*fixture())
    identity={"schema":SCHEMA,"ground_manifests":{}}
    d=tmp_path/digest(identity);d.mkdir()
    def publish():
        for name,records in t.items():
            pq.write_table(arrow_table(name,records),d/(name+".parquet"))
        write_json(d/"schema.json",SPECS);write_json(d/"policy.json",POLICY)
        write_json(d/"summary.json",summary(t,[]))
        write_json(d/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":d.name,
            "counts":{k:len(v) for k,v in t.items()},"files":{p.name:sha256_file(p) for p in d.iterdir() if p.name!="manifest.json"}})
    publish();verify(d)
    # Even a newly hashed, internally inconsistent product must be rejected.
    t["observations"][0]["time_candidate_id"]="missing"
    publish()
    with pytest.raises(ValueError,match="Orphan observation"):verify(d)
