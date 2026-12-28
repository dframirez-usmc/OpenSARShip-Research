"""Synthetic canonical source coverage and new VQA-first split regression."""
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from contextlib import contextmanager
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from opensarship import acquisition as acq, vtor_canonical as vc, dataset_model as dm, vtor_build as vb, stratified_split as ss, vqa
from opensarship.pipeline import sha256_file
from opensarship.split_exports import digest, write_json, verify_manifest
from test_vtor import fixture

def make_canonical(root,monkeypatch,*,records=None,image_bytes=None):
    """Build real canonical artifacts from small synthetic source records.

    Optional source records and payloads support downstream consumer tests
    without mocking the production canonical writer/reader or manifests.
    """
    f=fixture() if records is None else records
    image_bytes={} if image_bytes is None else image_bytes
    obs,images,raw,scenes,takes,edges,pairs,chars,*_=f
    # Four separate candidate vessels for stratification.
    for i,r in enumerate(obs):
        r.update(vessel_candidate_group_id="g"+str(i), canonical_observation_id="event"+str(i),
                 split_group_acquisition_id="acq",split_group_vessel_id="g"+str(i),split_group_id="all")
    source_files=[]
    for i,(im,x) in enumerate(zip(images,raw)):
        for kind,rel,data in (("image",im["relative_path"],image_bytes.get(im["image_id"],bytes([i+1])*5)),
                              ("xml",x["scene_id"]+"/Ship.xml",f'<Ship><unmapped attr="x">{i}</unmapped></Ship>'.encode())):
            path=root/"dataset"/"OpenSARShip_1"/rel
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            source_files.append(dict(destination="OpenSARShip_1/"+rel,file_kind=kind))
            if kind=="image":im["file_sha256"]=sha256_file(path)
            else:x.update(xml_relative_path=rel,xml_source_sha256=sha256_file(path),xml_parsed_sha256=sha256_file(path))
    doc=root/"dataset"/"OpenSARShip_1"/"ReadMe.pdf";doc.write_bytes(b"documentation")
    source_files.append(dict(destination="OpenSARShip_1/ReadMe.pdf",file_kind="documentation"))
    after={r["destination"]:((root/"dataset"/r["destination"]).stat().st_size,sha256_file(root/"dataset"/r["destination"])) for r in source_files}
    source={k:dict(sha256=k) for k in vc.SOURCE_FINGERPRINTS}
    source.update(approved_reference_status="PASSED", counts=dict(files=len(after),images=len(images),observations=len(obs)))
    manifest=SimpleNamespace(rows=source_files,after=after,metadata=dict(expected_file_inventory=source["file_inventory"]))
    monkeypatch.setattr(vc,"load_preparation_manifest",lambda *_:manifest)
    monkeypatch.setattr(vc,"derive_width_manifest",lambda *_:(manifest,[]))
    names=("df_compiled","df_compiled_images","df_ship_raw","df_scenes","df_data_take_groups",
           "df_vessel_identity_edges","df_cross_product_candidates","df_image_characteristics")
    frames={k:pd.DataFrame(v) for k,v in zip(names,f)}
    for k in ("df_image_geometry","df_image_channel_statistics","df_image_research_eligibility","df_phase9_observation_eda"):
        frames[k]=pd.DataFrame({"observation_id":[r["observation_id"] for r in obs]})
    frames["df_split_constraint_edges"]=pd.DataFrame(columns=["observation_id_a","observation_id_b","constraint_type","evidence_id"])
    monkeypatch.setattr(vc,"load_tables",lambda cfg,stage,keys:{k:frames[k] for k in keys})
    reference=root/vc.REFERENCE;reference.parent.mkdir(parents=True);reference.write_text("synthetic")
    path=vc.build(root,None,source)
    return path,source

def test_canonical_conserves_files_and_has_no_enhancements(tmp_path,monkeypatch):
    path,src=make_canonical(tmp_path,monkeypatch)
    m=vc.verify(path)
    assert m["counts"]["source_files"]==5 and m["counts"]["xml_documents"]==2
    catalog=vc.Catalog(tmp_path,path)
    # The builders use the extended Windows namespace; receipt paths and
    # workspace roots use ordinary spelling. Both must open the same catalog.
    assert vc.Catalog(tmp_path,Path(acq.ordinary_path(path))).manifest==m
    assert vc.Catalog(acq.filesystem_path(tmp_path),path).manifest==m
    outside=tmp_path/"not_canonical";outside.mkdir()
    with pytest.raises(ValueError,match="Canonical directory outside workspace"):
        vc.Catalog(tmp_path,outside)
    assert catalog.read("observations")["omitted"].null_count==2
    assert catalog.read("rasters")["eligible"].null_count==2
    assert b"<unmapped" in catalog.read("xml_documents")["xml_bytes"][0].as_py()
    files=catalog.read("source_files").to_pylist()
    assert {r["file_kind"] for r in files}=={"image","xml","documentation"}
    assert len(catalog.graph(node_types={"source_files","datasets"}))==6
    assert vc.build(tmp_path,None,src)==path
    model=dm.publish(tmp_path,path)
    c=dm.Catalog(tmp_path,model)
    assert dm.Catalog(tmp_path,Path(acq.ordinary_path(model))).canonical.manifest==m
    assert dm.Catalog(acq.filesystem_path(tmp_path),model).canonical.manifest==m
    with pytest.raises(ValueError,match="Model outside workspace"):
        dm.open_model(tmp_path,outside)
    assert c.mode=="canonical" and c.read("canonical.source_files").num_rows==5
    with pytest.raises(ValueError,match="Enhanced data"):
        c.read("enhanced.metadata.target_features")
    with pytest.raises(ValueError,match="VQA requires"):
        dm.export_vqa(tmp_path,model)
    source=catalog.source_path(files[0]["file_id"])
    source.write_bytes(b"tampered")
    with pytest.raises(ValueError,match="bytes differ"):
        catalog.source_path(files[0]["file_id"])


@pytest.mark.parametrize("parent,child,expected",[
    (r"D:\workspace\canonical", r"\\?\D:\workspace\canonical\snapshot", True),
    (r"\\?\D:\workspace\canonical", r"d:\workspace\canonical\snapshot", True),
    (r"\\server\share\canonical", r"\\?\UNC\server\share\canonical\snapshot", True),
    (r"\\?\UNC\server\share\canonical", r"\\server\share\canonical\snapshot", True),
    (r"D:\workspace\canonical", r"\\?\D:\workspace\canonical_elsewhere\snapshot", False),
    (r"D:\workspace\canonical", r"\\?\E:\workspace\canonical\snapshot", False),
    (r"\\server\share\canonical", r"\\?\UNC\server\other\canonical\snapshot", False),
])
def test_resolved_windows_containment_namespaces(parent,child,expected):
    # PureWindowsPath simulates resolve() results on any host, including the
    # ordinary/extended namespace mismatch that Windows exposed in v0.20.0.
    root=SimpleNamespace(resolve=lambda:PureWindowsPath(parent))
    path=SimpleNamespace(resolve=lambda:PureWindowsPath(child))
    assert acq.resolved_within(path,root) is expected


def test_resolved_containment_rejects_link_outside_workspace(tmp_path):
    family=tmp_path/"canonical";family.mkdir()
    outside=tmp_path/"outside";outside.mkdir()
    link=family/"escape"
    try:
        link.symlink_to(outside,target_is_directory=True)
    except (OSError,NotImplementedError):
        pytest.skip("Directory symbolic links unavailable on this host")
    assert not acq.resolved_within(link,family)


def test_partition_existing_samples_without_regeneration(tmp_path):
    source=tmp_path/"vqa"; source.mkdir()
    rows=[dict(sample_id=str(i),observation_id="a" if i%2 else "b",split="all",
               question="question "+str(i),answer="answer "+str(i)) for i in range(21)]
    pq.write_table(pa.Table.from_pylist(rows),source/"all.parquet",row_group_size=4)
    stage=tmp_path/"stage";stage.mkdir()
    counts=ss.partition_rows(source,stage,{"a":"train","b":"test"},{r["sample_id"] for r in rows})
    assert counts=={"train":10,"test":11}
    result=[]
    for partition in ("train","test"):
        data=pq.read_table(stage/(partition+".parquet")).to_pylist()
        assert all(r["split"]==partition for r in data)
        result.extend(dict(r,split="all") for r in data)
    assert sorted(result,key=lambda r:r["sample_id"])==sorted(rows,key=lambda r:r["sample_id"])

def test_sample_scan_guards_image_hashes_and_donors(tmp_path):
    rows=[dict(sample_id="a",observation_id="a",split="all",source_field="ais_taxonomy_type",
               short_label="cargo",donor_observation_ids=["donor"],image=dict(image_id="i1",sha256="same")),
          dict(sample_id="b",observation_id="b",split="all",source_field="ais_taxonomy_type",
               short_label="cargo",donor_observation_ids=[],image=dict(image_id="i2",sha256="same"))]
    pq.write_table(pa.Table.from_pylist(rows),tmp_path/"all.parquet")
    g=ss.Groups(["a","b","donor"])
    obs,labels,ids=ss.scan_samples(tmp_path,g)
    assert obs==ids=={"a","b"} and g.find("a")==g.find("b")==g.find("donor")
    assert labels["a"]=={("ais_taxonomy_type","cargo")}

def test_pipeline_plan_and_modes(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"tools"))
    import validate_release as runner
    p=runner.make_plan("dataset-pipeline",tmp_path,mode="canonical",workers=2)
    assert [s["name"] for s in p]==["pip-check","pytest","compile","dataset-pipeline"]
    assert "--mode" in p[-1]["argv"] and "canonical" in p[-1]["argv"]
    assert p[-1]["evidence"].endswith("dataset-pipeline.json")
    with pytest.raises(ValueError):runner.make_plan("dataset-pipeline",tmp_path,test_fraction=1)


def test_ordered_pipeline_overlay_and_frozen_split(tmp_path,monkeypatch):
    canonical,source=make_canonical(tmp_path,monkeypatch)
    cfg=SimpleNamespace(output_root=tmp_path/"prepared")
    calls=[]
    @contextmanager
    def prepare(root,stages):
        calls.append("prepare")
        yield cfg,source,"verified reuse"
    monkeypatch.setattr(dm.preparation,"canonical_preparation",prepare)
    monkeypatch.setattr(dm.preparation,"require_finalized_dataset",lambda *a,**k:(cfg,source))
    canon_build=vc.build
    def build_canon(*a):
        calls.append("canonical")
        return canon_build(*a)
    monkeypatch.setattr(vc,"build",build_canon)
    parent=tmp_path/"enhancements/vtor/snapshots"
    enhanced=parent/"fixture";enhanced.mkdir(parents=True)
    structural=tmp_path/"structural";structural.mkdir()
    graph=tmp_path/"graph";graph.mkdir()
    measurements=tmp_path/"measurements";measurements.mkdir()
    (measurements/"manifest.json").write_text("measurements")
    (enhanced/"manifest.json").write_text("enhanced")
    for name in ("observations","rasters","source_records","source_products"):
        table=pq.read_table(canonical/(name+".parquet"))
        if name=="observations":
            col=table.schema.get_field_index("omitted")
            table=table.set_column(col,"omitted",pa.array([False]*len(table),type=pa.bool_()))
        pq.write_table(table,structural/(name+".parquet"))
    obs=pq.read_table(structural/"observations.parquet").to_pylist()
    pq.write_table(pa.Table.from_pylist([dict(vessel_id=r["vessel_candidate_id"],component_id="component"+str(i)) for i,r in enumerate(obs)]),graph/"component_members.parquet")
    paths=dict(structural=structural,graph=graph,measurements=measurements)
    index=dict(relations={"test":{}},cohort=dict(targets=len(obs),images=len(obs)))
    monkeypatch.setattr(vb,"components",lambda *a:(index,paths))
    def enhance(*a,**k):
        calls.append("enhance")
        assert list((tmp_path/"enhancements/vtor/models/canonical").glob("*/manifest.json"))
        return enhanced
    monkeypatch.setattr(vb,"build",enhance)
    def export(root,measurement_dir,*,splits):
        calls.append("vqa")
        assert splits==("all",) and measurement_dir==measurements
        identity=dict(input_mode="enhancements",splits=["all"],
                      input_manifest_sha256=sha256_file(measurements/"manifest.json"))
        dest=tmp_path/"vqa"/digest(identity);dest.mkdir(parents=True,exist_ok=True)
        rows=[dict(sample_id=str(i),observation_id=r["observation_id"],split="all",
                   source_field="ais_taxonomy_type",short_label="cargo",
                   donor_observation_ids=[],image=dict(image_id="i"+str(i),sha256="hash"+str(i)),
                   question="vessel type?",answer="cargo") for i,r in enumerate(obs)]
        pq.write_table(pa.Table.from_pylist(rows),dest/"all.parquet")
        write_json(dest/"manifest.json",dict(schema=vqa.SCHEMA,identity=identity,identity_sha256=dest.name,
                   files={"all.parquet":sha256_file(dest/"all.parquet")},
                   counts={"all":dict(samples=len(rows),skipped_samples=0)}))
        return dest
    monkeypatch.setattr(vqa,"create_vqa_samples",export)
    split=ss.build
    def build_split(*a,**k):
        calls.append("split")
        return split(*a,**k)
    monkeypatch.setattr(ss,"build",build_split)
    baseline=dm.run(tmp_path,mode="canonical")
    assert calls==["prepare","canonical"] and set(baseline["local"]).isdisjoint({"enhanced","vqa","split"})
    calls.clear()
    result=dm.run(tmp_path,mode="enhanced",seed=42,test_fraction=.5)
    assert calls==["prepare","canonical","enhance","vqa","split"]
    assert result["digests"]["canonical"]==baseline["digests"]["canonical"]
    assert result["metrics"]["train_samples"]==result["metrics"]["test_samples"]==1
    partition=Path(result["local"]["split"])
    assert result["local"]["split_coverage"]["classes"][0]["status"]=="both"
    repeat=dm.run(tmp_path,mode="enhanced",seed=42,test_fraction=.5)
    assert result["digests"]==repeat["digests"]
    assert Path(repeat["local"]["split"])==partition
    # Changing even one original source field blocks the overlay.
    t=pq.read_table(structural/"source_records.parquet")
    c=t.schema.get_field_index("raw_fields_json")
    pq.write_table(t.set_column(c,"raw_fields_json",pa.array(["bad"]*len(t))),structural/"source_records.parquet")
    with pytest.raises(ValueError,match="changes canonical source_records"):
        dm.verify_overlay(canonical,paths)
