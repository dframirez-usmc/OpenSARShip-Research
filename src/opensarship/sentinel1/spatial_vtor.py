"""Independent, manifest-bound VTOR spatial evidence, not label/identity promotion.

The common reference is a verified *measurement raster*, not an assumption that
GRD and SLC grids are pixel-equivalent. All original registration evidence is
preserved in exact parent components.
"""
from collections import Counter, defaultdict
import math
from pathlib import Path
from statistics import median

from .. import acquisition as acq, vtor_canonical
from ..ossdd import metadata as om, vtor as ov
from ..ossdd.acquisition import directory
from ..runtime import counted_operation, progress
from ..split_exports import digest, require
from . import bulk, geolocation as geo, metadata, ossdd_batch as ob, ossdd_registration as ore, slc_batch as sb, slc_registration as slc, slc_recovery as sr, snapshots

SCHEMA="opensarship-vtor-sentinel1-spatial-v1"
FAMILY=("enhancements","vtor","sentinel1")
POLICY="Independent zero-based pixel-center transforms; exact measurement lineage; provisional geographic evidence and window overlap only; no absolute accuracy, correction, identity or label transfer."
SPECS={
    "products":"scene_id:s uuid:s product_type:s archive_sha256:s inventory_sha256:s metadata_status:s metadata_component:s",
    "measurements":"measurement_id:s scene_id:s measurement_path:s measurement_sha256:s annotation_path:s annotation_sha256:s polarization:s swath:s width_px:i height_px:i range_pixel_spacing_m:f azimuth_pixel_spacing_m:f metadata_status:s metadata_component:s",
    "raster_evidence":"dataset:s product_type:s raster_id:s observation_id:s patch_id:s scene_id:s chip_sha256:s baseline_status:s recovery_status:s selected_bands:i geographic_point_reviews:i band_center_separation_m:f quality_status:s component_path:s",
    "patch_evidence":"patch_id:s candidate_scene_count:i searched_scene_count:i searched_bands:i scene_id:s registration_status:s selected_bands:i geographic_point_reviews:i band_center_separation_m:f component_path:s",
    "transforms":"transform_id:s dataset:s product_type:s observation_id:s patch_id:s chip_sha256:s measurement_id:s component_path:s method:s native_channel_index:i native_i_channel:i native_q_channel:i i_ncc:f q_ncc:f exact_complex:b source_width_px:i source_height_px:i "+geo.TRANSFORM_FIELDS,
    "coordinates":"transform_id:s measurement_id:s dataset:s observation_id:s patch_id:s component_path:s burst_index:i burst_local_line:f azimuth_time_utc:s tie_time_span_max_s:f "+geo.POINT_FIELDS,
    "common_source_overlaps":"ossdd_transform_id:s native_transform_id:s measurement_id:s "+ore.SPECS["overlaps"],
    "common_source_pairs":"patch_id:s observation_id:s scene_id:s native_rasters:i band_level_overlaps:i polarizations:s center_inside_band_overlaps:i center_inside_both_polarizations:b status:s",
    "nodes":"node_id:s node_kind:s namespace:s external_id:s status:s",
    "edges":"edge_id:s source_node_id:s target_node_id:s relation:s evidence_id:s status:s",
    "scene_quality":"scene_id:s product_type:s native_rasters:i native_transform_rasters:i native_unresolved_rasters:i native_band_transforms:i native_exact_band_transforms:i native_coordinate_reviews:i linked_ossdd_patches:i ossdd_transform_patches:i ossdd_unresolved_patches:i ossdd_band_transforms:i ossdd_coordinate_reviews:i common_source_pairs:i",
}
POINTS=("chip_center","upper_left_center","upper_right_center","lower_left_center","lower_right_center")
GEO_OK={"grid_interpolation_candidate","slc_time_grid_interpolation_candidate"}


def rows(path,name):
    import pyarrow.parquet as pq
    return pq.read_table(path/(name+".parquet")).to_pylist()


def index(items,key):
    result={key(r):r for r in items}
    require(len(result)==len(items) and None not in result,"Repeated or absent spatial evidence key")
    return result


def key(r):
    return r["scene_id"],r["measurement_path"]


def measurement_id(m):
    return digest(["sentinel1-measurement",m["scene_id"],m["measurement_path"],m["measurement_sha256"]])


def open_ref(root,plan,r,family,schemas):
    p,m,rr=geo.component(root,r["path"],family,schemas,plan)
    require(rr==r,"Spatial evidence parent hash differs")
    return p,m,rr


def add_transform(t,m,chip,dataset,method,component,exact_complex=None):
    """Validate extent, signed permutation, native shape, and source hash."""
    w,h=t["width_px"],t["height_px"];sw=t.get("source_width_px") or w;sh=t.get("source_height_px") or h
    require((w,h)==(chip["width_px"],chip["height_px"]) and min(w,h,sw,sh)>0,"Source/native raster dimensions differ")
    require(m["metadata_status"]=="metadata_parsed" and t["measurement_sha256"]==m["measurement_sha256"] and t["polarization"]==m["polarization"],"Transform measurement lineage differs")
    require(ore.oc.affine(dict(t,chip_width=w,chip_height=h))=={k:t[k] for k in ("affine_a","affine_b","affine_c","affine_d","affine_e","affine_f")},"Unsupported or inconsistent pixel affine")
    corners=[geo.source_xy(t,x,y) for x in (0,w-1) for y in (0,h-1)]
    x0,y0=t["source_x0"],t["source_y0"]
    require(min(x for x,y in corners)==x0 and max(x for x,y in corners)==x0+sw-1 and
        min(y for x,y in corners)==y0 and max(y for x,y in corners)==y0+sh-1 and
        0<=x0<=m["width_px"]-sw and 0<=y0<=m["height_px"]-sh,"Transform source extent differs")
    require(t["status"] in ("provisional_pixel_transform","provisional_slc_pixel_transform","provisional_slc_offset_recovery_transform"),"Unexpected transform acceptance status")
    require(chip.get("sha256") and t.get("chip_sha256",chip["sha256"])==chip["sha256"],"Chip hash differs")
    x=dict(t,dataset=dataset,product_type="SLC" if method.startswith("slc") else "GRD",component_path=component,
        observation_id=chip.get("observation_id"),patch_id=chip.get("patch_id"),chip_sha256=chip["sha256"],measurement_id=m["measurement_id"],method=method,
        exact_complex=exact_complex,source_width_px=sw,source_height_px=sh)
    x["transform_id"]=digest(["sentinel1-transform",dataset,t["raster_id"],m["measurement_id"],x0,y0,t["orientation"]])
    return x


def project_point(p,t,mid):
    require(p["point_kind"] in POINTS,"Unknown geographic point kind")
    w,h=t["width_px"],t["height_px"]
    coords=dict(chip_center=((w-1)/2,(h-1)/2),upper_left_center=(0,0),upper_right_center=(w-1,0),lower_left_center=(0,h-1),lower_right_center=(w-1,h-1))
    x,y=coords[p["point_kind"]];sx,sy=geo.source_xy(t,x,y)
    require((p["chip_x"],p["chip_y"],p["source_x"],p["source_y"])==(x,y,sx,sy),"Geographic coordinate does not match pixel affine")
    require(p.get("measurement_sha256",t["measurement_sha256"])==t["measurement_sha256"],"Geographic measurement hash differs")
    if p["status"] in GEO_OK:
        require(p["latitude"] is not None and p["longitude"] is not None and math.isfinite(p["latitude"]) and math.isfinite(p["longitude"]) and -90<=p["latitude"]<=90 and -180<=p["longitude"]<=180,"Invalid geographic candidate")
    return dict(p,transform_id=t["transform_id"],measurement_id=mid,dataset=t["dataset"],observation_id=t["observation_id"],patch_id=t["patch_id"],component_path=t["component_path"])


def source_pairs(overlaps):
    result=[];groups=defaultdict(list)
    for r in overlaps:groups[r["patch_id"],r["observation_id"],r["scene_id"]].append(r)
    for (pid,oid,sid),rs in sorted(groups.items()):
        pols={r["polarization"] for r in rs}
        # Dual polarization must support the SAME native raster, not merely
        # independent observations/rasters within a grouped patch.
        inside=defaultdict(set)
        for r in rs:
            if r["native_center_inside"]:inside[r["native_raster_id"]].add(r["polarization"])
        result.append(dict(patch_id=pid,observation_id=oid,scene_id=sid,native_rasters=len({r["native_raster_id"] for r in rs}),
            band_level_overlaps=len(rs),polarizations=",".join(sorted(pols)),center_inside_band_overlaps=sum(r["native_center_inside"] for r in rs),
            center_inside_both_polarizations=any({"VV","VH"}<=v for v in inside.values()),status="provisional_common_source_pair_not_identity"))
    return result


def geographic_quality(points):
    centers=[p for p in points if p["point_kind"]=="chip_center" and p["status"] in GEO_OK]
    reviews=sum(p["status"] not in GEO_OK for p in points)
    sep=None
    if len(centers)==2 and {p["polarization"] for p in centers} in ({"VV","VH"},{"HH","HV"}):
        a,b=centers;sep=geo.distance_m((a["latitude"],a["longitude"]),(b["latitude"],b["longitude"]))
    return reviews,sep


def project_graph(tables):
    """Stable typed nodes/edges, with external VTOR keys preserved.

    No edge describes identity equivalence. Candidate registration and overlap
    edges are separate from the structural scene/measurement/raster edges.
    """
    nodes={};edges={}
    def node(kind,namespace,value,status=None):
        key=digest(["sentinel1-spatial-node",kind,namespace,value])
        row=dict(node_id=key,node_kind=kind,namespace=namespace,external_id=value,status=status)
        if key in nodes:require(nodes[key]==row,"Conflicting spatial graph node")
        else:nodes[key]=row
        return key
    def edge(a,b,relation,evidence=None,status="structural"):
        key=digest(["sentinel1-spatial-edge",a,b,relation,evidence])
        require(key not in edges,"Duplicate spatial graph edge")
        edges[key]=dict(edge_id=key,source_node_id=a,target_node_id=b,relation=relation,evidence_id=evidence,status=status)
    product={r["scene_id"]:node("source_product","sentinel1",r["scene_id"],r["metadata_status"]) for r in tables["products"]}
    measurement={}
    for m in tables["measurements"]:
        mid=m["measurement_id"];measurement[mid]=node("measurement","sentinel1",mid,m["metadata_status"])
        edge(measurement[mid],product[m["scene_id"]],"measurement_of_source_product")
    raster={};obs={};patch={}
    for r in tables["raster_evidence"]:
        d=r["dataset"];rid=r["raster_id"];raster[d,rid]=node("raster",d,rid,r["quality_status"])
        if d=="opensarship":
            oid=r["observation_id"];obs[oid]=node("observation",d,oid)
            edge(raster[d,rid],obs[oid],"native_raster_of_observation")
        else:
            pid=r["patch_id"];patch[pid]=node("patch",d,pid)
            edge(raster[d,rid],patch[pid],"ossdd_raster_of_patch")
    for p in tables["patch_evidence"]:
        pid=p["patch_id"];patch[pid]=node("patch","ossdd",pid)
    for t in tables["transforms"]:
        tid=t["transform_id"];n=node("pixel_transform","sentinel1",tid,t["status"])
        edge(raster[t["dataset"],t["raster_id"]],n,"raster_transform_candidate",tid,t["status"])
        edge(n,measurement[t["measurement_id"]],"transform_to_measurement",tid,t["status"])
    for p in tables["common_source_pairs"]:
        evidence=digest(["common-source-pair",p["scene_id"],p["patch_id"],p["observation_id"]])
        edge(patch[p["patch_id"]],obs[p["observation_id"]],"common_source_window_overlap_candidate",evidence,p["status"])
    return list(nodes.values()),list(edges.values())


class Component:
    """Read-only API for the exact independent spatial VTOR component."""
    def __init__(self,root,path):
        self.root=acq.filesystem_root(Path(root));self.directory=ov.owned(self.root,path,FAMILY,direct=True)
        self.manifest=bulk._plain_manifest(self.directory,SCHEMA);self.ref=ov.ref(self.root,self.directory)
        require(set(self.manifest["counts"])==set(SPECS),"Spatial VTOR relation roster differs")

    def read(self,relation,*,columns=None,filters=None):
        import pyarrow.parquet as pq
        require(relation in SPECS,"Unknown spatial VTOR relation")
        require(ov.ref(self.root,self.directory)==self.ref,"Spatial VTOR manifest changed")
        f=relation+".parquet";bulk._plain_manifest(self.directory,SCHEMA,only=[f])
        table=pq.read_table(self.directory/f,columns=columns,filters=filters)
        if filters is None:require(table.num_rows==self.manifest["counts"][relation],"Spatial VTOR relation count differs")
        return table


@counted_operation
def run(root,plan_path,grd_path,slc_batch_path,recovery_path,ossdd_batch_path):
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    cp=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"])
    cr=ov.ref(root,cp)
    gp,gm,gr=geo.component(root,grd_path,"geolocation",(geo.SCHEMA,),plan)
    bp,bm,br=geo.component(root,slc_batch_path,"slc_registration_batch",(sb.SCHEMA,),plan)
    rp,rm,rr=geo.component(root,recovery_path,"slc_offset_recovery",(sr.SCHEMA,),plan)
    op,oom,orr=geo.component(root,ossdd_batch_path,"ossdd_registration_batch",(ob.SCHEMA,),plan)
    gpar,bpar,rpar,opar=(m["identity"]["parents"] for m in (gm,bm,rm,oom))
    require(bpar["canonical"]==rpar["canonical"]==cr and rpar["batch"]==br and rpar["metadata"]==bpar["metadata"] and rpar["plan_only"] is False,"SLC batch/recovery lineage differs")
    require(opar["geolocation"]==gr and opar["metadata"]==gpar["metadata"],"OSSDD GRD lineage differs")
    gmp,_,gmr=open_ref(root,plan,gpar["metadata"],"metadata",metadata.SUPPORTED_SCHEMAS)
    smp,_,smr=open_ref(root,plan,bpar["metadata"],"metadata",metadata.SUPPORTED_SCHEMAS)
    obs=index(rows(cp,"observations"),lambda r:r["observation_id"])
    roster={r["scene_id"]:r for r in plan["rows"]}
    native=index([r for r in rows(cp,"rasters") if r["kind"]=="native" and r["representation"]=="Patch"],lambda r:r["raster_id"])
    native={k:r for k,r in native.items() if obs[r["observation_id"]]["scene_id"] in roster}
    catalog=om.Catalog(root,opar["ossdd_metadata"]["path"])
    require(ov.ref(root,catalog.directory)==opar["ossdd_metadata"] and catalog.manifest["identity"]["canonical"]==cr,"OSSDD catalogue/canonical lineage differs")
    comp=ov.Component(root,catalog.manifest["identity"]["component"]["path"])
    compref=catalog.manifest["identity"]["component"];require(ov.ref(root,comp.directory)==compref,"OSSDD structural parent differs")
    patch_ids=set(index(comp.read("patches").to_pylist(),lambda r:r["patch_id"]))
    files=index(comp.read("source_files").to_pylist(),lambda r:r["file_id"])
    patches=index([dict(r,sha256=files[r["file_id"]]["sha256"]) for r in comp.read("rasters").to_pylist() if r["role"] in ("vv","vh")],lambda r:r["raster_id"])
    tables={k:[] for k in SPECS};refs=[gr,br,rr,orr,gmr,smr,cr,opar["ossdd_metadata"],compref]
    for kind,mp,mr in (("GRD",gmp,gmr),("SLC",smp,smr)):
        for p in rows(mp,"products"):
            if roster[p["scene_id"]]["product_type"]==kind:
                tables["products"].append(dict(p,metadata_status=p["status"],metadata_component=mr["path"]))
        for m in rows(mp,"measurements"):
            if roster[m["scene_id"]]["product_type"]==kind:
                tables["measurements"].append(dict(m,measurement_id=measurement_id(m),metadata_status=m["status"],metadata_component=mr["path"]))
    product_rows=index(tables["products"],lambda r:r["scene_id"])
    require(set(product_rows)==set(roster),"Metadata product roster differs")
    for c in plan["records"]:
        require(c["status"]=="eligible" and product_rows[c["scene_id"]]["uuid"]==c["record"]["id"],"Metadata catalogue product identity differs")
    measures=index(tables["measurements"],key)
    raster_state={};transform_lookup={};point_groups=defaultdict(list);transforms_by=defaultdict(list)
    def ingest(path,ref,method,kind,dataset,rasters,exact=None):
        local={}
        for t in rows(path,"transforms"):
            rid=t["raster_id"];m=measures[key(t)];chip=rasters[rid]
            require(roster[t["scene_id"]]["product_type"]==kind,"Transform product type differs")
            if dataset=="opensarship":
                require(t["observation_id"]==chip["observation_id"] and obs[chip["observation_id"]]["scene_id"]==t["scene_id"],"Native observation lineage differs")
            else:require(t["patch_id"]==chip["patch_id"] and t["polarization"].lower()==chip["role"],"OSSDD patch/band lineage differs")
            k=(dataset,rid,t["scene_id"],t["measurement_path"])
            require(k not in transform_lookup,"Duplicate or competing raster/measurement transform")
            v=add_transform(t,m,chip,dataset,method,ref["path"],exact(t) if exact else None)
            transform_lookup[k]=v;local[k]=v;tables["transforms"].append(v)
            transforms_by[dataset,rid].append(v)
        point_seen=set()
        for p in rows(path,"coordinates"):
            k=(dataset,p["raster_id"],p["scene_id"],p["measurement_path"]);t=local[k]
            pk=k+(p["point_kind"],);require(pk not in point_seen,"Duplicate geographic point");point_seen.add(pk)
            v=project_point(p,t,t["measurement_id"]);tables["coordinates"].append(v);point_groups[dataset,p["raster_id"]].append(v)
        require(len(point_seen)==5*len(local),"Incomplete geographic point roster")

    for e in rows(gp,"raster_evidence"):
        rid=e["raster_id"];require(rid not in raster_state and obs[native[rid]["observation_id"]]["scene_id"]==e["scene_id"] and e["observation_id"]==native[rid]["observation_id"],"GRD evidence roster differs")
        raster_state[rid]=(e,gr["path"],None)
    ingest(gp,gr,"grd_native","GRD","opensarship",native)
    batch_scenes=rows(bp,"scenes")
    require({r["scene_id"] for r in batch_scenes}=={s for s,r in roster.items() if r["product_type"]=="SLC"} and len(batch_scenes)==len(bpar["scene_components"]) and
        {(r["component_path"],r["manifest_sha256"]) for r in batch_scenes}=={(r["path"],r["sha256"]) for r in bpar["scene_components"]} and all(r["status"]=="source_checkpoint_complete" for r in batch_scenes),"SLC scene checkpoint roster incomplete")
    for r in progress(batch_scenes,desc="Consolidate SLC scene evidence",report_each=True):
        scpath,scm,scref=open_ref(root,plan,dict(path=r["component_path"],sha256=r["manifest_sha256"]),"slc_registration",(slc.SCHEMA,))
        require(scm["identity"]["parents"]==sb.parents(root,plan,smr,cr,r["scene_id"],bpar["search_radius_px"],bpar["search_strategy"]),"SLC scene checkpoint lineage differs")
        refs.append(scref)
        for e in rows(scpath,"raster_evidence"):
            rid=e["raster_id"];require(rid not in raster_state and e["scene_id"]==r["scene_id"]==obs[native[rid]["observation_id"]]["scene_id"] and e["observation_id"]==native[rid]["observation_id"] and e["chip_sha256"]==native[rid]["sha256"],"SLC evidence roster differs")
            raster_state[rid]=(e,scref["path"],None)
        centers=index(rows(scpath,"center_residuals"),lambda r:(r["raster_id"],r["measurement_path"]))
        ingest(scpath,scref,"slc_geographic","SLC","opensarship",native,lambda t:centers[t["raster_id"],t["measurement_path"]]["exact_i_fraction"]==centers[t["raster_id"],t["measurement_path"]]["exact_q_fraction"]==1)
    recover=index(rows(rp,"raster_evidence"),lambda r:r["raster_id"])
    require(set(recover)=={rid for rid,(e,_,_) in raster_state.items() if roster[e["scene_id"]]["product_type"]=="SLC" and not e["selected_bands"]},"Recovery target roster differs")
    for rid,e in recover.items():
        old,path,_=raster_state[rid];require(e["prior_status"]==old["status"] and e["chip_sha256"]==native[rid]["sha256"] and e["observation_id"]==old["observation_id"] and e["scene_id"]==old["scene_id"],"Recovery target lineage differs")
        raster_state[rid]=(old,path,e)
    ingest(rp,rr,"slc_offset_recovery","SLC","opensarship",native,lambda t:True)
    require(set(raster_state)==set(native),"Canonical native Patch raster evidence roster differs")
    for rid,(e,path,re) in sorted(raster_state.items()):
        count=e["selected_bands"]+(re["selected_bands"] if re else 0);ts=transforms_by["opensarship",rid];ps=point_groups["opensarship",rid]
        require(len(ts)==count,"Native band transform coverage differs")
        reviews,sep=geographic_quality(ps)
        tables["raster_evidence"].append(dict(dataset="opensarship",product_type=roster[e["scene_id"]]["product_type"],raster_id=rid,observation_id=e["observation_id"],scene_id=e["scene_id"],
            chip_sha256=native[rid]["sha256"],baseline_status=e["status"],recovery_status=re["status"] if re else None,selected_bands=count,geographic_point_reviews=reviews,band_center_separation_m=sep,
            quality_status="provisional_transform_coordinate_review" if reviews else "provisional_transform_candidate" if count else "unresolved_registration_review",component_path=rr["path"] if re else path))
    osc=rows(op,"scenes")
    require(len(osc)==len(opar["scene_components"]) and {(r["component_path"],r["manifest_sha256"]) for r in osc}=={(r["path"],r["sha256"]) for r in opar["scene_components"]} and all(r["status"]=="source_checkpoint_complete" for r in osc),"OSSDD scene checkpoint roster incomplete")
    for r in progress(osc,desc="Verify OSSDD scene evidence",report_each=True):
        _,m,ref=open_ref(root,plan,dict(path=r["component_path"],sha256=r["manifest_sha256"]),"ossdd_registration",(ore.SCHEMA,))
        require(m["identity"]["parents"]==ob.parents(root,plan,gmr,gr,opar["ossdd_metadata"],r["scene_id"],opar["strategy"],opar["coarse_factor"]),"OSSDD scene checkpoint lineage differs")
        refs.append(ref)
    pc=index(rows(op,"patch_consistency"),lambda r:r["patch_id"])
    require(set(pc)==patch_ids,"OSSDD patch evidence roster differs")
    ingest(op,orr,"ossdd_grd","GRD","ossdd",patches)
    patch_counts=Counter(t["patch_id"] for t in tables["transforms"] if t["dataset"]=="ossdd")
    patch_points=defaultdict(list)
    for point in tables["coordinates"]:
        if point["dataset"]=="ossdd":patch_points[point["patch_id"]].append(point)
    for pid,p in sorted(pc.items()):
        count=patch_counts[pid];require(count==(2 if p["status"]=="provisional_dual_band_transform" else 0),"OSSDD patch transform roster differs")
        reviews,sep=geographic_quality(patch_points[pid])
        tables["patch_evidence"].append(dict(p,registration_status=p["status"],selected_bands=count,geographic_point_reviews=reviews,band_center_separation_m=sep))
    for rid,c in sorted(patches.items()):
        p=pc[c["patch_id"]];ts=transforms_by["ossdd",rid];ps=point_groups["ossdd",rid]
        reviews,sep=geographic_quality(ps)
        tables["raster_evidence"].append(dict(dataset="ossdd",product_type="GRD",raster_id=rid,patch_id=c["patch_id"],scene_id=p["scene_id"],chip_sha256=c["sha256"],
            baseline_status=p["status"],selected_bands=len(ts),geographic_point_reviews=reviews,quality_status="provisional_transform_coordinate_review" if reviews else "provisional_transform_candidate" if ts else "unresolved_registration_review",component_path=orr["path"]))
    # Independently reproduce the window intersection and validate exact
    # measurement identity; band-level overlaps never imply vessel identity.
    native_transforms=defaultdict(list)
    for t in tables["transforms"]:
        if t["dataset"]=="opensarship" and t["product_type"]=="GRD":native_transforms[t["measurement_id"]].append(t)
    actual=[]
    for t in tables["transforms"]:
        if t["dataset"]!="ossdd":continue
        for r in ore.overlap_rows([t],native_transforms[t["measurement_id"]]):actual.append(dict(r,ossdd_transform_id=t["transform_id"]))
    def overlap_key(r):return (r["patch_id"],r["ossdd_raster_id"],r["observation_id"],r["native_raster_id"],r["scene_id"],r["polarization"],r["measurement_sha256"])
    expected=index(rows(op,"overlaps"),overlap_key);recreated=index(actual,overlap_key)
    require(set(expected)==set(recreated),"Common-source overlap roster differs")
    for k,r in sorted(recreated.items()):
        e=expected[k];require(all(e[f]==r[f] for f in e),"Common-source overlap geometry differs")
        t=next(t for t in transforms_by["opensarship",r["native_raster_id"]] if t["scene_id"]==r["scene_id"] and t["polarization"]==r["polarization"] and t["measurement_sha256"]==r["measurement_sha256"])
        tables["common_source_overlaps"].append(dict(r,native_transform_id=t["transform_id"],measurement_id=t["measurement_id"]))
    tables["common_source_pairs"]=source_pairs(tables["common_source_overlaps"])
    quality=defaultdict(Counter)
    for e in tables["raster_evidence"]:
        if e["dataset"]!="opensarship":continue
        q=quality[e["scene_id"]];q.update({"native_rasters":1,"native_transform_rasters":int(e["selected_bands"]>0),"native_unresolved_rasters":int(not e["selected_bands"]),"native_coordinate_reviews":e["geographic_point_reviews"]})
    for t in tables["transforms"]:
        q=quality[t["scene_id"]];prefix="native" if t["dataset"]=="opensarship" else "ossdd"
        q[prefix+"_band_transforms"]+=1
        if prefix=="native" and (t.get("exact_complex") is True or t.get("exact_pixel_fraction")==1):q["native_exact_band_transforms"]+=1
    for p in tables["patch_evidence"]:
        if p["scene_id"] is not None:
            q=quality[p["scene_id"]];q["linked_ossdd_patches"]+=1;q["ossdd_transform_patches" if p["selected_bands"] else "ossdd_unresolved_patches"]+=1
    for p in tables["coordinates"]:
        if p["dataset"]=="ossdd" and p["status"] not in GEO_OK:quality[p["scene_id"]]["ossdd_coordinate_reviews"]+=1
    for p in tables["common_source_pairs"]:quality[p["scene_id"]]["common_source_pairs"]+=1
    fields=[x.split(":")[0] for x in SPECS["scene_quality"].split()][2:]
    for sid,p in sorted(roster.items()):tables["scene_quality"].append(dict(scene_id=sid,product_type=p["product_type"],**{k:quality[sid][k] for k in fields}))
    summary=dict(canonical_products=len(roster),source_measurements=len(measures),native_rasters=len(native),ossdd_patches=len(pc),
        ossdd_linked_patches=sum(p["searched_scene_count"]>0 for p in pc.values()),common_source_band_overlaps=len(tables["common_source_overlaps"]),
        common_source_pairs=len(tables["common_source_pairs"]),common_source_center_inside_dual_band_pairs=sum(r["center_inside_both_polarizations"] for r in tables["common_source_pairs"]),
        geographic_point_rows=len(tables["coordinates"]),verified_registrations=0,labels_transferred=0,accepted_vessel_associations=0)
    for kind in ("GRD","SLC"):
        for k in fields:
            summary[kind.lower()+"_"+k]=sum(r[k] for r in tables["scene_quality"] if r["product_type"]==kind)
    for dataset in ("opensarship","ossdd"):
        values=[r["band_center_separation_m"] for r in (tables["raster_evidence"] if dataset=="opensarship" else tables["patch_evidence"]) if r.get("band_center_separation_m") is not None and (dataset=="ossdd" or r["dataset"]==dataset)]
        summary[dataset+"_paired_center_count"]=len(values);summary[dataset+"_paired_center_median_m"]=median(values) if values else None;summary[dataset+"_paired_center_max_m"]=max(values) if values else None
    tables["nodes"],tables["edges"]=project_graph(tables)
    summary.update(graph_nodes=len(tables["nodes"]),graph_edges=len(tables["edges"]))
    require(all(ov.ref(root,directory(root,*acq.safe_parts(r["path"])))==r for r in refs),"Spatial VTOR parent changed")
    return snapshots.publish(root,FAMILY,SCHEMA,dict(plan=bulk._plan_ref(root,plan),canonical=cr,grd=gr,slc_batch=br,slc_recovery=rr,ossdd_batch=orr,
        metadata=[gmr,smr],ossdd_metadata=opar["ossdd_metadata"],policy=POLICY),SPECS,tables,summary,
        csv_tables=("scene_quality","raster_evidence","patch_evidence","common_source_pairs"))
