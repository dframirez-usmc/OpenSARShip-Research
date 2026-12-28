import numpy as np
import pytest

from opensarship.ossdd import registration as r, association as a


def random_chip(seed=14):
    return np.random.default_rng(seed).uniform(1,100,(19,23)).astype(np.float32)


def test_affine_translation_and_exact():
    chip = random_chip()
    patch = np.random.default_rng(9).uniform(1,100,(70,80)).astype(np.float32)
    patch[16:35,29:52] = chip*2+12
    matches, stats = r.search(patch, {"c":(chip,r.anchors(chip))})
    assert len(matches)==1
    assert (matches[0]["offset_x"], matches[0]["offset_y"]) == (29,16)
    assert matches[0]["correlation"] == 1
    assert not matches[0]["exact_pixels"]
    assert r.agreement(chip,chip)["exact_pixels"]
    assert stats["proposals_tested"] >= 1


def test_duplicate_translation_not_forced():
    chip = random_chip()
    patch = np.random.default_rng(9).uniform(1,100,(70,80)).astype(np.float32)
    patch[3:22,4:27] = chip
    patch[36:55,44:67] = chip
    matches,_ = r.search(patch,{"c":(chip,r.anchors(chip))})
    assert {(m["offset_x"],m["offset_y"]) for m in matches}=={(4,3),(44,36)}


def test_rejection():
    chip = random_chip()
    assert not r.anchors(np.zeros((20,20)))
    assert r.agreement(chip,-chip) is None
    assert r.agreement(chip,random_chip(36)) is None
    assert r.agreement(chip,chip.copy()*np.nan) is None
    matches,_=r.search(chip[:10,:10],{"c":(chip,r.anchors(chip))})
    assert not matches


def test_names_and_xml():
    assert a.prefix("5cd4_2473_496")=="5cd4"
    assert a.prefix("5CD4_2")=="5cd4"
    assert a.prefix("5cd4_n") is None
    assert a.uid("S1A_IW_GRDH_1SDV_20170101T123456_20170101T123521_012345_012ABC_5CD4")=="5cd4"
    assert a.uid("S1A_IW_SLC__1SDV_20170101T123456_20170101T123521_012345_012ABC_5CD4") is None
    meta=dict(sar_upper_left_x=100,sar_upper_left_y=150,sar_lower_right_x=122,
              sar_lower_right_y=168,center_x=111,center_y=156)
    assert r.crop_anchor(meta,23,19)==(11,6,100,150)
    assert r.crop_anchor(meta,23,30) is None
    assert r.crop_anchor(dict(meta,center_x=None),23,19) is None


def test_shape_and_strict_interior():
    assert r.contains(dict(annotation_kind="aabb",coordinates=[1,2,5,7]),3,4)
    assert not r.contains(dict(annotation_kind="aabb",coordinates=[1,2,5,7]),1,4)
    assert r.contains(dict(annotation_kind="rbb",coordinates=[0,2,2,0,4,2,2,4]),2,2)
    assert not r.contains(dict(annotation_kind="rbb",coordinates=[0,2,2,0,4,2,2,4]),0,2)
    assert not r.contains(dict(annotation_kind="rbb",coordinates=[0,0,4,0,4,4,2,1]),2,2)


def patch(pid):
    return dict(patch_id=pid,complete=True,pair_shape_agrees=True,patch_key="5cd4_1",source_split="train")


def detection(did,pid,coords=(1,1,8,8),flags=()):
    return dict(detection_id=did,patch_id=pid,coordinates=coords,annotation_kind="aabb",geometry_flags=list(flags))


def registration(rid,pid,oid,x=3,y=3):
    return dict(registration_id=rid,patch_id=pid,observation_id=oid,offset_x=0,offset_y=0,
                width=12,height=12,target_x=x,target_y=y)


def search(pid,origins=1,state="registration_candidates"):
    return dict(patch_id=pid,candidate_patch_origins=origins,status=state)


def test_repeat_and_ambiguity_and_unmatched():
    p=[patch("p1"),patch("p2"),patch("p3"),patch("p4")]
    d=[detection("d1","p1"),detection("d2","p2"),detection("d3","p3"),detection("d4","p4")]
    m=[registration("r1","p1","o"),registration("r2","p2","o"),
       registration("r3","p3","o"),registration("r4","p3","another")]
    c,s,g=a.evidence_rows(p,d,m,[search("p1"),search("p2"),search("p3"),search("p4",0,"not_evaluated")])
    assert [x["status"] for x in s]==["unique_review_candidate","unique_review_candidate","ambiguous_candidate","not_evaluated"]
    assert len(g)==1 and g[0]["patch_ids"]==["p1","p2"]
    assert len(c)==4
    _,s,_=a.evidence_rows([patch("p1")],[detection("d1","p1"),detection("d2","p1")],
                          [registration("r1","p1","o")],[search("p1")])
    assert all(x["status"]=="ambiguous_candidate" for x in s)
    _,s,_=a.evidence_rows([patch("p1")],[detection("d1","p1",flags=["outside"])],
                          [registration("r1","p1","o")],[search("p1")])
    assert s[0]["status"]=="flagged_candidate"


def test_pilot_deterministic_and_group_spread():
    p = [dict(patch(x),patch_key=pre+"_"+str(i)) for i in range(8)
         for pre,x in [( "5cd4","a"+str(i)),("6fe1","b"+str(i))]]
    x=a.select_patches(p,2)
    assert x==a.select_patches(list(reversed(p)),2)
    assert {s[0] for s in x}=={"a","b"}
    assert a.select_patches(p,None)=={r["patch_id"] for r in p}


@pytest.mark.parametrize("path_form", ["ordinary", "extended", "relative", "multiband"])
def test_build_actual_tiffs_and_replay(tmp_path, monkeypatch, path_form):
    """Actual pixel matching, exact hashed source paths and durable artifact replay."""
    from io import BytesIO
    from pathlib import Path
    import zipfile
    import pyarrow as pa
    import pyarrow.parquet as pq
    import tifffile
    from opensarship.ossdd import acquisition as src, setup, vtor as ov
    from opensarship.split_exports import read_json,write_json
    from test_dataset_model import make_canonical
    from test_vtor import fixture

    chip = random_chip()
    raster = np.random.default_rng(9).uniform(1,100,(700,700)).astype(np.float32)
    raster[16:35,29:52] = chip
    vh_chip=random_chip(91) if path_form=="multiband" else chip
    vh_raster=raster.copy()
    vh_raster[16:35,29:52]=vh_chip
    def tiff(array):
        buf=BytesIO()
        tifffile.imwrite(buf,array, **({"metadata":{"axes":"CYX"},"photometric":"minisblack"} if array.ndim==3 else {}))
        return buf.getvalue()
    archive=tmp_path/"downloads/ossdd"/src.ARCHIVE
    archive.parent.mkdir(parents=True)
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("OSSDD/metadata.csv","file_name,split,class\n5cd4_7.tif,train,water\n")
        for band in ("VV","VH"):
            z.writestr(f"OSSDD/Chip_{band}/Chip_{band}_5cd4_7.tif",tiff(raster if band=="VV" else vh_raster))
        z.writestr("OSSDD/Rotated_Masks/Rotated_Mask_5cd4_7.tif",tiff(np.zeros_like(raster,dtype=np.uint8)))
        z.writestr("OSSDD/Metadata_aabb/Metadata_aabb_5cd4_7.txt","1\n1 32 18 47 31\n")
        z.writestr("OSSDD/Metadata_rbb/Metadata_rbb_5cd4_7.txt","1\n1 32 18 47 18 47 31 32 31 40 23\n")
    monkeypatch.setattr(src,"ARCHIVE_SHA256",src.sha256(archive))
    comp=ov.run(tmp_path,setup(tmp_path,offline=True)["local"]["catalog"])["local"]["component"]
    # Build the actual canonical artifact and model with their real writers,
    # schemas, manifests, versioned directory layout and verified readers.
    # Only the pre-canonical source inputs are synthetic.
    scene="S1A_IW_GRDH_1SDV_20170101T123456_20170101T123521_012345_012ABC_5CD4"
    records=fixture()
    obs, images, raw, scenes, _, _, _, chars, _, _=records
    for row in (obs[0],raw[0],scenes[0]):
        row["scene_id"]=scene
    obs[0].update(sar_upper_left_x=100,sar_upper_left_y=150,
                  sar_lower_right_x=122,sar_lower_right_y=168,center_x=111,center_y=156)
    images[0]["relative_path"]=scene+"/Patch/a_vv.tif"
    chars[0].update(image_width_px=23,image_height_px=19)
    if path_form=="multiband":
        images[0].update(relative_path=scene+"/Patch/a.tif",resolved_polarization=None)
        chars[0]["image_channel_count"]=2
    canonical,_=make_canonical(tmp_path,monkeypatch,records=records,
                                image_bytes={images[0]["image_id"]:tiff(np.stack([vh_chip,chip]) if path_form=="multiband" else chip)})
    model=a.dataset_model.publish(tmp_path,canonical)
    bound_manifests={p:src.sha256(p/"manifest.json") for p in (canonical,model)}
    path=tmp_path/"dataset"/"OpenSARShip_1"/images[0]["relative_path"]
    canonical_rel=canonical.relative_to(a.acq.filesystem_root(tmp_path)).as_posix()
    assert canonical_rel == f"enhancements/vtor/canonical/{a.vtor_canonical.VERSION}/{canonical.name}"
    # Preserve genuine model and manifest verification. Only vary the spelling
    # of the verified return path to retain the Windows namespace regressions.
    # The extended case uses the real open_model result without wrapping it.
    if path_form not in ("extended","multiband"):
        open_model=a.dataset_model.open_model
        def alternate_path(*args):
            mode, paths=open_model(*args)
            returned_path=Path(a.acq.ordinary_path(paths["canonical"])) if path_form=="ordinary" else Path(canonical_rel)
            return mode,dict(paths,canonical=returned_path)
        monkeypatch.setattr(a.dataset_model,"open_model",alternate_path)
    result=a.build(tmp_path,comp,model)
    # References must remain portable, independent of API path spelling.
    assert result["metrics"]["registration_candidates"]==(2 if path_form=="multiband" else 1)
    assert result["metrics"]["detections_by_status"]=={"unique_review_candidate":2}
    assert result["metrics"]["accepted_associations"]==0
    assert a.build(tmp_path,comp,model)==result
    assert {p:src.sha256(p/"manifest.json") for p in bound_manifests} == bound_manifests
    dest=Path(result["local"]["association"])
    catalog=a.Catalog(tmp_path,dest)
    assert catalog.manifest["identity"]["canonical"]["path"] == canonical_rel
    assert catalog.read("detection_status").num_rows==2
    assert catalog.graph().number_of_edges()==(10 if path_form=="multiband" else 5)
    rows=catalog.read("registrations").to_pylist()
    if path_form=="multiband":
        assert {r["polarization"]:r["canonical_channel_index"] for r in rows}=={"VV":1,"VH":0}
        assert {r["polarization_evidence"] for r in rows}=={"pixel_content_candidate_only"}
        assert all(r["canonical_source_polarization"] is None for r in rows)
    row=rows[0]
    assert (row["offset_x"],row["offset_y"],row["target_x"],row["target_y"])==(29,16,40,22)
    assert (row["candidate_scene_origin_x"],row["candidate_scene_origin_y"])==(71,134)
    # Manifest rehash alone cannot bypass independent replay.
    file=dest/"registrations.parquet"
    table=pq.read_table(file)
    pq.write_table(pa.Table.from_pylist([dict(row,offset_x=30)]+rows[1:],schema=table.schema),file)
    m=read_json(dest/"manifest.json")
    m["files"][file.name]=src.sha256(file)
    write_json(dest/"manifest.json",m)
    with pytest.raises(ValueError,match="replay differs: registrations"):
        a.build(tmp_path,comp,model)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError,match="Canonical raster bytes differ"):
        a.build(tmp_path,comp,model)


def test_no_search_is_not_unmatched():
    for state in ("no_usable_templates","no_product_uid_candidate"):
        _,status,_=a.evidence_rows([patch("p")],[detection("d","p")],[],[search("p",0,state)])
        assert status[0]["status"]=="unsearched_"+state


def test_native_channel_layouts(tmp_path):
    import tifffile
    array=np.stack([random_chip(),random_chip(42)],axis=-1)
    p=tmp_path/"native.tif"
    tifffile.imwrite(p,array,photometric="minisblack",metadata={"axes":"YXS"},planarconfig="contig")
    assert np.array_equal(a.native_channels(p,23,19,2),array)
    assert a.native_channels(p,23,19,1) is None
    assert a.native_channels(p,19,23,2) is None
    tifffile.imwrite(p,np.moveaxis(array,-1,0),photometric="minisblack")
    assert np.array_equal(a.native_channels(p,23,19,2),array)
    tifffile.imwrite(p,array[...,0].astype(np.complex64))
    assert a.native_channels(p,23,19,1) is None
