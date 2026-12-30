"""Offline structural lineage, source-window geometry and supplemental isolation."""
from pathlib import Path
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import acquisition as acq, dataset_model, vtor_canonical, runtime
from opensarship.ossdd.vtor import ref
from opensarship.sentinel1 import bulk, metadata, geolocation as geo, slc_registration as slc, slc_batch as sb, slc_recovery as sr, ossdd_registration as ore, ossdd_batch as ob, spatial_vtor as sv, siblings, supplemental, snapshots, planning, cdse
from opensarship.split_exports import digest, read_json, write_json
from test_sentinel1_bulk import model, plan, GRD, SLC, IDS, lookup, raw_catalogue, product
from test_sentinel1_acquisition import Response, Token, opener, no_network, safe_bytes


def test_counted_progress_counts_done_and_suppresses_fast_nested(capsys):
    @runtime.counted_operation
    def work():
        for _ in runtime.progress(range(2),desc="Scenes",report_each=True):
            with runtime.timed_operation("Fast measurement materialization"):
                list(runtime.progress(range(7),desc="Fast nested raster loop"))
    work()
    log=capsys.readouterr().out
    assert "done 0/2 | to-do 2" in log and "done 1/2 | to-do 1" in log and "COMPLETE | done 2/2 | to-do 0" in log
    assert "Fast" not in log and "\r" not in log and "%" not in log
    assert not runtime.COUNTED.get()
    @runtime.counted_operation
    def interrupted():
        for i in runtime.progress(range(3),desc="Scenes",report_each=True):
            if i==1:raise RuntimeError("stop")
    with pytest.raises(RuntimeError):interrupted()
    assert "STOPPED | done 1/3 | to-do 2" in capsys.readouterr().out


def test_spatial_vtor_and_supplemental_archive_lifecycle(tmp_path,model,monkeypatch):
    root=acq.filesystem_root(tmp_path)
    source=root/read_json(model/"manifest.json")["identity"]["components"]["canonical"]["path"]
    ident=dict(schema=vtor_canonical.SCHEMA,fixture="spatial")
    cp=source.parent/digest(ident);cp.mkdir()
    native=[dict(raster_id="gr",observation_id="a",kind="native",representation="Patch",width_px=8,height_px=6,sha256="gr-sha"),
            dict(raster_id="sl",observation_id="b",kind="native",representation="Patch",width_px=8,height_px=6,sha256="sl-sha")]
    files={};counts={}
    for name in (*bulk.RELATIONS,"rasters"):
        values=native if name=="rasters" else pq.read_table(source/(name+".parquet")).to_pylist()
        f=cp/(name+".parquet");pq.write_table(pa.Table.from_pylist(values),f);files[f.name]=acq.hash_file(f);counts[name]=len(values)
    write_json(cp/"manifest.json",dict(schema=vtor_canonical.SCHEMA,identity=ident,identity_sha256=cp.name,files=files,counts=counts))
    pp,p=bulk.discover(root,dataset_model.publish(root,cp),lookup=lookup);parent=bulk._plan_ref(root,p);cr=ref(root,cp)
    def publish(family,schema,parents,specs,relations,summary=None):
        return snapshots.publish(root,("enhancements","sentinel1",family),schema,parents,specs,relations,summary or {})[0]
    measurements=[dict(scene_id=sid,uuid=IDS[sid],measurement_path=pol+".tiff",measurement_sha256=sid+pol,
        annotation_path=pol+".xml",annotation_sha256=sid+pol+"-xml",polarization=pol,swath="IW1" if sid==SLC else "IW",
        width_px=64,height_px=64,status="metadata_parsed") for sid in (GRD,SLC) for pol in ("VV","VH")]
    products=[dict(scene_id=sid,uuid=IDS[sid],product_type=kind,archive_sha256=sid+"-archive",status="metadata_parsed") for sid,kind in ((GRD,"GRD"),(SLC,"SLC"))]
    mp=publish("metadata",metadata.SCHEMA,dict(plan=parent),{k:metadata.SPECS[k] for k in ("products","measurements")},dict(products=products,measurements=measurements));mr=ref(root,mp)
    def trans(sid,rid,pol,x,y,w,h,orientation="identity",**kw):
        row=dict(scene_id=sid,raster_id=rid,measurement_path=pol+".tiff",measurement_sha256=sid+pol,polarization=pol,
            source_x0=x,source_y0=y,width_px=w,height_px=h,orientation=orientation,
            **ore.oc.affine(dict(source_x0=x,source_y0=y,chip_width=w,chip_height=h,orientation=orientation)),status="provisional_pixel_transform")
        return dict(row,**kw)
    def points(ts,**kw):
        pts=[]
        for t in ts:
            for a in geo.coordinate_rows(t,None):
                a.update(status="grid_interpolation_candidate" if t["scene_id"]==GRD else "slc_time_grid_interpolation_candidate",latitude=10.,longitude=20.)
                pts.append(dict(a,**kw))
        return pts
    gr=[trans(GRD,"gr",pol,12,12,8,6,observation_id="a",native_channel_index=i,ncc=1.,exact_pixel_fraction=1.) for i,pol in enumerate(("VV","VH"))]
    gp=publish("geolocation",geo.SCHEMA,dict(plan=parent,metadata=mr),geo.SPECS,
        dict(raster_evidence=[dict(scene_id=GRD,observation_id="a",raster_id="gr",selected_bands=2,status="provisional_dual_band_transform")],
        transforms=gr,coordinates=points(gr,observation_id="a")));grref=ref(root,gp)
    baseline=dict(scene_id=SLC,observation_id="b",raster_id="sl",chip_sha256="sl-sha",selected_bands=0,status="ambiguous_or_no_high_component")
    slspec={k:slc.SPECS[k] for k in ("raster_evidence","transforms","coordinates","center_residuals")}
    sp=publish("slc_registration",slc.SCHEMA,sb.parents(root,p,mr,cr,SLC,64,"geographic"),slspec,dict(raster_evidence=[baseline],transforms=[],coordinates=[],center_residuals=[]));sref=ref(root,sp)
    bp=publish("slc_registration_batch",sb.SCHEMA,dict(plan=parent,canonical=cr,metadata=mr,search_strategy="geographic",search_radius_px=64,scene_components=[sref]),
        sb.SPECS,dict(scenes=[dict(scene_id=SLC,component_path=sref["path"],manifest_sha256=sref["sha256"],status="source_checkpoint_complete")],scene_offsets=[]));br=ref(root,bp)
    st=[trans(SLC,"sl",pol,18,18,8,6,observation_id="b",chip_sha256="sl-sha",status="provisional_slc_offset_recovery_transform",swath="IW1",
        native_i_channel=2*i,native_q_channel=2*i+1,i_ncc=1.,q_ncc=1.) for i,pol in enumerate(("VV","VH"))]
    recovery=dict(baseline,prior_status=baseline["status"],status="provisional_exact_offset_recovery",selected_bands=2)
    # SLC coordinate rows have exact per-band measurement hashes.
    rp=publish("slc_offset_recovery",sr.SCHEMA,dict(plan=parent,canonical=cr,metadata=mr,batch=br,plan_only=False),sr.SPECS,
        dict(recovery_priors=[],registrations=[],raster_evidence=[recovery],transforms=st,
        coordinates=[dict(q,observation_id="b",chip_sha256="sl-sha",measurement_sha256=SLC+q["polarization"]) for q in points(st)]))
    catpath=root/"enhancements/vtor/ossdd/metadata/fixture";catpath.mkdir(parents=True)
    comppath=root/"enhancements/vtor/ossdd/components/fixture";comppath.mkdir(parents=True)
    for x in (catpath,comppath):write_json(x/"manifest.json",dict(fixture=True))
    catref=ref(root,catpath);compref=ref(root,comppath)
    class Catalog:
        directory=catpath
        manifest={"identity":{"canonical":cr,"component":compref}}
    class Comp:
        directory=comppath
        def read(self,k):
            return pa.Table.from_pylist({"patches":[dict(patch_id="p"),dict(patch_id="unlinked")],
                "source_files":[dict(file_id=pol,sha256=pol+"-sha") for pol in ("VV","VH")],
                "rasters":[dict(raster_id=pol,patch_id="p",file_id=pol,role=pol.lower(),width_px=20,height_px=30) for pol in ("VV","VH")]}[k])
    monkeypatch.setattr(sv.om,"Catalog",lambda *a:Catalog())
    monkeypatch.setattr(sv.ov,"Component",lambda *a:Comp())
    op0=publish("ossdd_registration",ore.SCHEMA,ob.parents(root,p,mr,grref,catref,GRD,"adaptive",16),{},{});oref=ref(root,op0)
    ot=[trans(GRD,pol,pol,5,5,20,30,"transpose",patch_id="p",source_width_px=30,source_height_px=20,exact_pixel_fraction=1.) for pol in ("VV","VH")]
    overlaps=list(ore.overlap_rows(ot,gr))
    op=publish("ossdd_registration_batch",ob.SCHEMA,dict(plan=parent,metadata=mr,geolocation=grref,ossdd_metadata=catref,strategy="adaptive",coarse_factor=16,scene_components=[oref]),ob.SPECS,
        dict(scenes=[dict(scene_id=GRD,component_path=oref["path"],manifest_sha256=oref["sha256"],status="source_checkpoint_complete")],
        patch_consistency=[dict(patch_id="p",candidate_scene_count=1,searched_scene_count=1,searched_bands=2,scene_id=GRD,status="provisional_dual_band_transform"),
        dict(patch_id="unlinked",candidate_scene_count=0,searched_scene_count=0,searched_bands=0,status="no_product_hypothesis")],transforms=ot,
        coordinates=points(ot,patch_id="p"),overlaps=overlaps))
    dest,s=sv.run(root,pp,gp,bp,rp,op)
    assert s["grd_native_transform_rasters"]==s["slc_native_transform_rasters"]==1
    assert s["ossdd_linked_patches"]==1 and s["grd_ossdd_transform_patches"]==1 and s["common_source_band_overlaps"]==2 and s["common_source_pairs"]==1
    assert s["common_source_center_inside_dual_band_pairs"]==1 and s["geographic_point_rows"]==30
    assert s["labels_transferred"]==s["accepted_vessel_associations"]==0
    graph=sv.Component(root,dest)
    assert graph.read("edges",filters=[("relation","=","common_source_window_overlap_candidate")]).num_rows==1
    assert graph.read("nodes").num_rows==s["graph_nodes"]
    assert sv.run(root,pp,gp,bp,rp,op)[0]==dest

    # Supplemental nomination from exact same-take catalogue evidence.
    sibling=GRD[:-4]+"DCBA";uid="98765432-aaaa-bbbb-cccc-000000000001"
    def catalogue(key,rs):
        vals=[json.loads(raw_catalogue(n))["value"][0] for n in (GRD,SLC)]
        vals.append(dict(vals[0],Id=uid,Name=sibling+".SAFE"))
        return dict(group_key=list(key),**siblings.normalize_group(key,json.dumps({"value":vals}).encode()))
    sd,_=siblings.run(root,pp,lookup=catalogue)
    supplement,pl=supplemental.prepare(root,pp,sd,dest)
    assert supplemental.summary(pl)["supplemental_products"]==1
    assert pl["rows"][0]["canonical_observations"]==0 and pl["records"][0]["record"]["id"]==uid
    assert not (root/"downloads").exists()
    with pytest.raises(ValueError,match="authorization"):
        bulk.run(root,supplement,mode="download",supplemental=True,max_download_bytes=100000)
    status=bulk.run(root,supplement,scope="GRD",supplemental=True,lookup=no_network,opener=no_network)
    assert status["metrics"]["remaining_selected_products"]==1
    sp=planning.Product(sibling,uid,0,10000)
    result=bulk.run(root,supplement,mode="download",scope="GRD",supplemental=True,authorize_download=True,max_download_bytes=100000,
        min_free_bytes=planning.RESERVE,tokens=Token(),lookup=lambda p:pl["records"][0],opener=opener([Response(safe_bytes(sp))],[]))
    assert result["metrics"]["verified_this_run"]==1
    assert (root/"downloads/sentinel1/supplemental/grd"/uid/sp.archive_name).is_file()
    assert not (root/"downloads/sentinel1/bulk").exists()
    offline=bulk.run(root,supplement,mode="offline",supplemental=True,lookup=no_network,opener=no_network)
    assert offline["metrics"]["verified_this_run"]==1
    (op/"summary.json").write_text("{}")
    with pytest.raises(ValueError,match="hash mismatch"):sv.run(root,pp,gp,bp,rp,op)
