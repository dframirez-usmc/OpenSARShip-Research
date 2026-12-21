"""Independent read-only audit regressions, including omitted-node bridges."""
import math
from pathlib import Path
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import benchmark_audit as ba
from opensarship import vqa


FIELD = "marinetraffic_taxonomy_type"


def row(i, oid, field=FIELD, label="Cargo Barge", numeric=None, sha=None, donor=(), image=None):
    return dict(sample_id=str(i), observation_id=oid, split="all", source_field=field,
                short_label=label, short_label_numeric=numeric, provenance="observed_source",
                donor_observation_ids=list(donor), review_flags=[], image=dict(image_id=image or "i"+oid, sha256=sha or "h"+oid,
                     representation="Patch_Uint8"), question="q", answer="a")


def files(tmp_path, records, assignment, *, mutate=None):
    src=tmp_path/"vqa"; src.mkdir(); dest=tmp_path/"split"; dest.mkdir()
    # Explicit float/list types even when the test population has only nulls or empty lists.
    source=pa.Table.from_pylist(records)
    for field,typ in (("short_label_numeric",pa.float64()),("donor_observation_ids",pa.list_(pa.string())),("review_flags",pa.list_(pa.string()))):
        i=source.schema.get_field_index(field); source=source.set_column(i,field,source[field].cast(typ))
    pq.write_table(source,src/"all.parquet", row_group_size=1)
    for s in ("train","test"):
        result=source.filter(pa.array([assignment[r["observation_id"]]==s for r in records]))
        result=result.set_column(result.schema.get_field_index("split"),"split",pa.array([s]*len(result)))
        if mutate and s=="test": result=mutate(result)
        pq.write_table(result,dest/(s+".parquet"),row_group_size=3)
    return src,dest


def test_independent_transitive_closure_and_cargo_diagnostic(tmp_path,monkeypatch):
    ids=["a","b","c","d","e","omitted","x","y"]
    graph=ba.EvidenceGraph(ids)
    graph.member("vessel_candidate_group_id","g","a")
    graph.member("vessel_candidate_group_id","g","b")
    graph.link("exact_content","native","b","omitted")
    graph.member("strong_identifier_component","v","omitted")
    graph.member("strong_identifier_component","v","c")
    graph.member("canonical_observation_id","event","d")
    graph.member("canonical_observation_id","event","e")
    assignment={o:("test" if o in ("x","y") else "train") for o in ids if o!="omitted"}
    records=[row(i,o,sha="same" if o in ("c","d") else None, label="Cargo Barge" if o in "abcde" else "Other",donor=["omitted"] if o=="e" else [])
             for i,o in enumerate(assignment)]
    src,dest=files(tmp_path,records,assignment)
    monkeypatch.setattr(ba,"BATCH_SIZE",2)
    stats,counts,images=ba.scan_partitions(src,dest,assignment,graph)
    expected={o:("a" if o in "abcde" else o) for o in assignment}
    components,leakage=ba.verify_protection(graph,assignment,expected)
    assert counts=={"train":5,"test":2} and images==7
    assert components["omitted"]=="a" and leakage["answer_donor"]["witness_edges"]==1
    d=ba.diagnose_class(FIELD,"Cargo Barge",stats,graph,components,{o:dict(observation_id=o) for o in ids},assignment)
    assert d["observations"]==5 and d["protected_groups"]==1
    assert d["groups"][0]["canonical_observations"]==6
    assert {e["kind"] for e in d["groups"][0]["witness_edges"]} >= {"exact_content","answer_donor","emitted_image_sha256"}
    assert next(r for r in stats.tables(components,assignment)["class_coverage"] if r["label"]=="Cargo Barge")["status"]=="single_protected_group"
    with pytest.raises(ValueError,match="crosses"):
        ba.verify_protection(graph,dict(assignment,e="test"),expected)
    with pytest.raises(ValueError,match="Recorded protected component"):
        ba.verify_protection(graph,assignment,dict(expected,e="e"))


def test_detect_mutated_partition_not_only_ids(tmp_path):
    records=[row(0,"a"),row(1,"b")]; assignment={"a":"train","b":"test"}
    src,dest=files(tmp_path,records,assignment,mutate=lambda t:t.set_column(t.schema.get_field_index("answer"),"answer",pa.array(["tampered"])))
    with pytest.raises(ValueError,match="row values"):
        ba.scan_partitions(src,dest,assignment,ba.EvidenceGraph(assignment))


def test_numeric_circular_and_weighting_and_figures(tmp_path):
    stats=ba.TaskStatistics()
    for i,oid,split,value in [(0,"a","train",100),(1,"a","train",100),(2,"b","test",50)]:
        r=row(i,oid,field="ais_length_m",label=str(value),numeric=value,image="image"+str(i))
        stats.add(r,split)
    for i,angle in enumerate((359,1)):
        stats.add(row(i,"a",field="derived_ais_image_heading_deg",label=str(angle),numeric=angle,image="angle"+str(i)),"train")
    # A genuinely conflicting observation-level target is not silently reweighted.
    stats.add(row(9,"b",field="ais_length_m",label="60",numeric=60,image="new"),"test")
    tables=stats.tables({"a":"a","b":"b"},{"a":"train","b":"test"})
    single=next(r for r in tables["numeric_statistics"] if r["field"]=="ais_length_m" and r["partition"]=="all")
    assert single["consistent_units"]==1 and single["conflicting_units"]==1 and single["mean"]==100
    angle=next(r for r in tables["numeric_statistics"] if r["field"].startswith("derived") and r["partition"]=="all")
    assert min(angle["circular_mean_deg"],360-angle["circular_mean_deg"])<1e-6 and angle["circular_resultant_length"]>.99
    assert angle["weighting"]=="image"
    tables["group_sizes"]=[dict(observations=1,groups=2)]
    from opensarship.benchmark_figures import render
    render(tmp_path,tables)
    for name in ("task_support","numeric_distributions","protected_groups","answer_provenance"):
        assert (tmp_path/f"figure_{name}.svg").stat().st_size>100
        assert (tmp_path/f"figure_{name}.png").stat().st_size>100


def test_comparison_and_validation_plan(tmp_path):
    from validate_release import make_plan, stage_line
    plan=make_plan("dataset-pipeline",tmp_path)
    assert plan[-1]["name"]=="benchmark-audit" and plan[-2]["name"]=="dataset-pipeline"
    for kwargs in ({"mode":"canonical"},{"catalog_only":True},{"skip_split":True}):
        assert make_plan("dataset-pipeline",tmp_path,**kwargs)[-1]["name"]=="dataset-pipeline"
    receipt=dict(digests={"canonical":"a","split":"b"},metrics={"samples":12})
    assert ba.compare_receipts(receipt,receipt)["identical_digests"]
    assert not ba.compare_receipts(receipt,dict(receipt,digests={"canonical":"a"}))["identical_digests"]
    assert stage_line(b"\n","[VTOR 01]")==b""
    assert stage_line(b"Path: D:\\data\\test\n","[VTOR 01]")==b"[VTOR 01] INFO | Path:\nD:\\data\\test\n"
    assert stage_line(b"Path: /tmp/data\n","")==b"Path:\n/tmp/data\n" or sys.platform=="win32"


def test_audit_report_integration_with_real_parquet_and_identity_evidence(tmp_path, monkeypatch):
    from opensarship import vtor, vtor_graph
    from opensarship.split_exports import write_json, read_json, membership_digest
    from opensarship.pipeline import sha256_file
    assignment={"a":"train","b":"train","c":"train","d":"test"}
    records=[row(i,o,label="Cargo Barge" if o in "ab" else "Other") for i,o in enumerate(assignment)]
    source,dest=files(tmp_path,records,assignment)
    canonical=tmp_path/"canonical";canonical.mkdir()
    graphdir=tmp_path/"graph";graphdir.mkdir()
    obs=[dict(observation_id=o,vessel_candidate_id="v"+o,time_candidate_id="time"+o,scene_id="scene"+o,
              data_take_group_id="take"+o,sar_datetime_utc="2017-01-01T00:00:00Z",product_type="SLC",
              legacy_vessel_group_id="g"+o,legacy_event_id="event"+o) for o in assignment]
    pq.write_table(pa.Table.from_pylist(obs),canonical/"observations.parquet")
    pq.write_table(pa.Table.from_pylist([dict(observation_id=o,group_kind="vessel_candidate_group_id",group_id="shared" if o in "ab" else o) for o in assignment]),canonical/"group_members.parquet")
    pq.write_table(pa.table({"observation_id_a":pa.array([],type=pa.string()),"observation_id_b":pa.array([],type=pa.string()),
                             "constraint_type":pa.array([],type=pa.string()),"evidence_id":pa.array([],type=pa.string())}),canonical/"constraint_edges.parquet")
    pq.write_table(pa.Table.from_pylist([dict(observation_id=o,field="ais_mmsi",value="same",evidence_id="i"+o) for o in assignment]),canonical/"vessel_identifiers.parquet")
    pq.write_table(pa.Table.from_pylist([dict(observation_id=o,field="mt_elaborated_type",text_value="Cargo Barge" if o in "ab" else "Other") for o in assignment]),canonical/"vessel_attributes.parquet")
    pq.write_table(vtor_graph.arrow("component_members",[dict(vessel_id="v"+o,component_id="g"+o,status="unresolved") for o in assignment]),graphdir/"component_members.parquet")
    pq.write_table(vtor_graph.arrow("pair_reviews",[dict(pair_id="p",observation_id_a="a",observation_id_b="b",mmsi_state="agree",identity_status="identifier_supported")]),graphdir/"pair_reviews.parquet")
    counts={"train":3,"test":1}
    identity=dict(seed=42,test_fraction=.25,source_membership=membership_digest(assignment),
                  **{s+"_membership":membership_digest(o for o,p in assignment.items() if p==s) for s in counts})
    write_json(dest/"split_lock.json",dict(identity=identity,**{s+"_observation_ids":[o for o,p in assignment.items() if p==s] for s in counts}))
    pq.write_table(pa.Table.from_pylist([dict(observation_id=o,split=p,component_id="a" if o in "ab" else o) for o,p in assignment.items()]),dest/"assignments.parquet")
    classes=[dict(source_field=FIELD,label="Cargo Barge",observations=2,train=2,test=0,independent_groups=1,status="single_protected_group"),
             dict(source_field=FIELD,label="Other",observations=2,train=1,test=1,independent_groups=2,status="both")]
    write_json(dest/"coverage.json",dict(classes=classes,groups=3,largest_group=2,observations=4,samples=counts,
               train_groups=2,test_groups=1,actual_test_observations=1))
    write_json(source/"coverage.json",dict(all=dict(fields={FIELD:dict(created=4,observations=4,possible=5,skipped={"unavailable_label":1},provenance={"observed_source":4})})))
    vm=dict(counts=dict(all=dict(samples=4,skipped_samples=1)))
    sm=dict(identity=identity,counts={s:dict(samples=n,observations=n) for s,n in counts.items()})
    monkeypatch.setattr(ba,"resolve_inputs",lambda *args:(dict(canonical=canonical,vqa=source,split=dest),dict(graph=graphdir),dict(counts={"observations":4}),vm,sm))
    receipt=dict(digests={"canonical":"a","split":"b"},metrics={"samples":4})
    result=ba.audit(tmp_path,receipt,tmp_path/"reports/audit",previous=receipt)
    assert result["metrics"]["diagnostic_observations"]==2 and result["metrics"]["diagnostic_groups"]==1
    out=Path(result["local"]["report_directory"])
    d=read_json(out/"class_group_diagnostic.json")["groups"][0]
    assert len(d["source_identifier_evidence"])==2 and "value" not in d["source_identifier_evidence"][0]
    assert d["identity_pair_reviews"][0]["mmsi_state"]=="agree"
    assert d["distinct_scenes"]==2
    rec=read_json(out/"reproducibility_receipt.json")
    assert all(sha256_file(out/name)==sha for name,sha in rec["report_files"].items())
    assert (out/"figure_class_coverage.svg").exists() and result["local"]["comparison"]["identical_digests"]
    with pytest.raises(ValueError,match="new directory"):
        ba.audit(tmp_path,receipt,out)


def test_dataset_runner_recognizes_live_stage_and_keeps_plain_logs(tmp_path, monkeypatch):
    import validate_release as runner
    script=tmp_path/"build_dataset.py"
    script.write_text('print("[VTOR 01] RUNNING | Preparation")\nprint("\\x1b[32mPASSED\\x1b[0m checksum")\nprint()\nprint("File: D:\\\\data\\\\test")\nprint("[VTOR 01] PASSED | Preparation | 0.1 s")\n')
    output=[]
    monkeypatch.setattr(runner,"emit",output.append)
    log=tmp_path/"stage.log"
    assert runner.run_command([sys.executable,"-u",str(script)],log,root=tmp_path,color="always",progress="never")==0
    assert b"\x1b[36mRUNNING\x1b[0m" in b"".join(output)
    assert b"\x1b[1;32mPASSED\x1b[0m" in b"".join(output)
    raw=log.read_bytes()
    assert b"\x1b" not in raw and b"File:\nD:\\data\\test\n" in raw
    plan=runner.make_plan("dataset-pipeline",tmp_path,compare_receipt=tmp_path/"prior.json")
    assert plan[-1]["argv"][-2:]==["--compare",str(tmp_path/"prior.json")]
