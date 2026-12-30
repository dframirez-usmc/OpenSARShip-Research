"""Independent original SLC I/Q component registration using bounded annotation-derived geographic priors.

Test every verified sub-swath, polarization and compatible I/Q component.
Require distinct native components, exact shared integer geometry, and valid
single-burst coverage. No phase fitting, resampling, amplitude-only promotion,
GRD/SLC pixel equivalence, vessel matching or label changes.
"""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import zipfile

import numpy as np

from .. import acquisition as acq, vtor_canonical
from ..ossdd.acquisition import directory
from ..ossdd.association import native_channels
from ..ossdd.vtor import ref
from ..runtime import counted_operation, progress
from ..split_exports import require
from . import bulk, geolocation as geo, registration as reg, slc_geometry as sg, snapshots, inverse_grid as ig, slc_diagnostics as sd

SCHEMA="opensarship-sentinel1-slc-registration-v3"
POLICY="bounded geographic inverse or reported-center candidate prior; raw real/imaginary comparison; independent I/Q and polarization; all available swaths; valid single-burst windows; no calibrated accuracy or acceptance; exact dual-band center-offset diagnostics only (3 observations, .25 pixel tolerance)"
BASE="scene_id:s observation_id:s raster_id:s chip_sha256:s native_channel_count:i native_polarization:s"
MEAS="measurement_path:s measurement_sha256:s polarization:s swath:s"
PRIOR="prior_method:s prior_position_id:s prior_index:i prior_burst_index:i prior_center_x:f prior_center_y:f prior_roundtrip_m:f"
COMPARISON=BASE+" "+MEAS+" "+PRIOR+" native_channel_index:i native_component:s source_component:s reported_center_x:f reported_center_y:f chip_width:i chip_height:i source_x0:i source_y0:i orientation:s ncc:f second_ncc:f peak_margin:f normalized_rmse:f exact_pixel_fraction:f search_boundary:b burst_window_valid:b status:s error:s"
SPECS={
    "registrations":COMPARISON,
    "window_comparisons":COMPARISON,
    "search_priors":BASE+" "+MEAS+" "+PRIOR+" reported_latitude:f reported_longitude:f azimuth_time_utc:s status:s",
    "raster_evidence":BASE+" expected_native_components:i compared_hypotheses:i high_hypotheses:i selected_bands:i status:s",
    "transforms":BASE+" "+MEAS+" native_i_channel:i native_q_channel:i source_x0:i source_y0:i width_px:i height_px:i orientation:s affine_a:i affine_b:i affine_c:i affine_d:i affine_e:i affine_f:i i_ncc:f q_ncc:f status:s",
    "coordinates":BASE+" "+MEAS+" point_kind:s chip_x:f chip_y:f source_x:f source_y:f "+sg.COORD_FIELDS,
    "center_residuals":BASE+" "+MEAS+" "+sd.CENTER_FIELDS,
    "scene_offsets":sd.OFFSET_FIELDS,
    "source_groups":sg.MEAS+" rasters:i inverse_cells:i inverse_skipped_cells:i scored_candidates:i status:s error:s",
}
FAILURE={"source_measurement_review","native_raster_review","reported_center_missing","burst_geometry_unavailable","component_comparison_review","nonfinite_or_constant_patch_review","nonfinite_residual_review","geographic_prior_unavailable","geographic_prior_ambiguous","prior_comparison_incomplete"}


def read_chip(root,chip):
    rel=chip["relative_path"];require(rel.startswith("dataset/"),"Chip outside canonical source tree")
    path=directory(root,*acq.safe_parts(rel)[:-1])/Path(rel).name
    acq.check_plain(path);require(path.is_file() and acq.hash_file(path)==chip["sha256"],"Canonical chip hash differs")
    a=native_channels(path,chip["width_px"],chip["height_px"],chip["channel_count"],allow_complex=True,max_channels=4)
    require(a is not None and all(3<=d<=reg.MAX_CHIP for d in a.shape[:2]),"Unsupported SLC chip shape or TIFF layout")
    require(a.shape[2] in ((1,2) if np.iscomplexobj(a) else (2,4)),"Expected complex or paired scalar SLC channels")
    return a


def native_parts(a):
    if np.iscomplexobj(a):
        return [(i,k,a[:,:,i].real if k=="I" else a[:,:,i].imag,(k,)) for i in range(a.shape[2]) for k in ("I","Q")]
    return [(i,"scalar",a[:,:,i],("I","Q")) for i in range(a.shape[2])]


def compare(source,a,burst,cx,cy,radius):
    """Retain independent component scores; never silently combine I/Q."""
    h,w=a.shape[:2]
    for i,k,plane,allowed in native_parts(a):
        for sc in allowed:
            base=dict(native_channel_index=i,native_component=k,source_component=sc,reported_center_x=cx,
                      reported_center_y=cy,chip_width=w,chip_height=h)
            try:
                r=reg.match(source.real if sc=="I" else source.imag,plane,cx,cy,radius)
                if r.get("source_x0") is not None:
                    r["burst_window_valid"]=burst.window_valid(r["source_x0"],r["source_y0"],w,h)
                    if not r["burst_window_valid"] and r["status"]=="provisional_high_concordance":
                        r["status"]="high_concordance_burst_window_review"
                yield dict(**base,**r)
            except (ValueError,TypeError,RuntimeError,OverflowError) as exc:
                yield dict(**base,status="component_comparison_review",error=str(exc)[:240])


def reported_position(rows):
    """Only unique canonical SAR-center coordinates; never substitute AIS."""
    available=[r for r in rows if r["kind"]=="sar_center" and r["status"]=="available" and r["frame"]=="reported_geographic"]
    if len(available)!=1:return None
    r=available[0];lat,lon=r["latitude"],r["longitude"]
    if not (lat is not None and lon is not None and math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180):return None
    return r


def propose_windows(burst,inverse,position,cx,cy,strategy):
    if strategy=="reported":
        if cx is None or cy is None:return [dict(prior_method="reported",status="reported_center_missing")]
        return [dict(prior_method="reported",prior_index=0,prior_center_x=cx,prior_center_y=cy,status="reported_prior_candidate")]
    if inverse is None or position is None:
        return [dict(prior_method="geographic",status="geographic_prior_unavailable")]
    base=dict(prior_method="geographic",prior_position_id=position["position_id"],reported_latitude=position["latitude"],reported_longitude=position["longitude"])
    candidates=ig.burst_priors(burst,inverse,position["latitude"],position["longitude"])
    if not candidates:return [dict(**base,status="geographic_prior_no_solution")]
    if len(candidates)>16:return [dict(**base,status="geographic_prior_ambiguous")]
    return [dict(**base,prior_index=i,prior_burst_index=p["burst_index"],prior_center_x=p["source_x"],prior_center_y=p["source_y"],
                 prior_roundtrip_m=p["roundtrip_residual_m"],azimuth_time_utc=sg.iso(p["azimuth_time_s"]),status=p["status"]) for i,p in enumerate(candidates)]


def compare_windows(source,a,burst,priors,cx,cy,radius):
    """Retain every prior comparison; summarize without counting duplicate windows twice."""
    h,w=a.shape[:2];all_rows=[]
    for p in priors:
        extra={field.split(":")[0]:p.get(field.split(":")[0]) for field in PRIOR.split()}
        if p.get("prior_center_x") is None:
            for i,k,plane,allowed in native_parts(a):
                for sc in allowed:
                    all_rows.append(dict(**extra,native_channel_index=i,native_component=k,source_component=sc,
                        reported_center_x=cx,reported_center_y=cy,chip_width=w,chip_height=h,status=p["status"]))
            continue
        for r in compare(source,a,burst,p["prior_center_x"],p["prior_center_y"],radius):
            r.update(extra,reported_center_x=cx,reported_center_y=cy)
            if r["status"]=="provisional_high_concordance" and p.get("prior_burst_index") is not None and r["source_y0"]//burst.lines!=p["prior_burst_index"]:
                r["status"]="other_burst_peak_review"
            all_rows.append(r)
    groups=defaultdict(list)
    for r in all_rows:groups[r["native_channel_index"],r["native_component"],r["source_component"]].append(r)
    result=[]
    for _,rs in sorted(groups.items()):
        highs={tuple(r[k] for k in ("source_x0","source_y0","orientation")):r for r in rs if r["status"]=="provisional_high_concordance"}
        best=max(rs,key=lambda r:r.get("ncc") if r.get("ncc") is not None else -2.)
        if any(r["status"] in FAILURE for r in rs):
            best=dict(best,status="prior_comparison_incomplete")
        elif len(highs)>1:best=dict(best,status="geographic_prior_ambiguous")
        elif len(highs)==1:best=next(iter(highs.values()))
        result.append(best)
    return result,all_rows


def geometry_key(r):
    return (r["swath"],r["source_x0"],r["source_y0"],r["chip_width"],r["chip_height"],r["orientation"])


def select(rows,native_count,source_complete=True):
    """Reject missing, conflicting or reused component assignments."""
    if not source_complete or not rows or any(r["status"] in FAILURE for r in rows):
        return [],"incomplete_source_or_component_review"
    if type(native_count) is not int or native_count<1:return [],"native_component_count_review"
    parts={(r["native_channel_index"],r["native_component"]) for r in rows}
    # Complex values expose I and Q explicitly; real stacks expose scalar
    # channels. All underlying native components must be accounted for.
    if parts=={(i,k) for i in range(native_count) for k in ("I","Q")}:
        count=2*native_count;complex_layout=True
    elif parts=={(i,"scalar") for i in range(native_count)}:
        count=native_count;complex_layout=False
    else:return [],"native_component_coverage_review"
    if count not in (2,4):return [],"native_component_count_review"
    groups=defaultdict(list)
    for r in rows:
        groups[(r["swath"],r["polarization"],r["measurement_sha256"])].append((r["native_channel_index"],r["native_component"],r["source_component"]))
    expected={(i,k,c) for i,k in parts for c in ((k,) if complex_layout else ("I","Q"))}
    if any(len(rs)!=len(expected) or set(rs)!=expected for rs in groups.values()):
        return [],"incomplete_component_matrix_review"
    if not any(r.get("ncc") is not None for r in rows):return [],"no_scored_component_hypotheses"
    best=[]
    for part in sorted(parts):
        high=[r for r in rows if (r["native_channel_index"],r["native_component"])==part and r["status"]=="provisional_high_concordance"]
        if len(high)!=1:return [],"ambiguous_or_no_high_component"
        best+=high
    bands=defaultdict(list)
    for r in best:bands[r["polarization"]].append(r)
    if len(bands)*2!=count or len({geometry_key(r) for r in best})!=1:
        return [],"component_or_band_geometry_disagreement"
    for pol,rs in bands.items():
        if len(rs)!=2 or {r["source_component"] for r in rs}!={"I","Q"} or len({r["measurement_sha256"] for r in rs})!=1:
            return [],"component_assignment_conflict"
        if complex_layout and len({r["native_channel_index"] for r in rs})!=1:
            return [],"complex_channel_assignment_conflict"
    label=rows[0].get("native_polarization")
    if len(bands)==1 and label and label not in bands:return [],"native_polarization_conflict"
    return [tuple(sorted(rs,key=lambda r:r["source_component"])) for _,rs in sorted(bands.items())],("provisional_dual_band_complex_transform" if len(bands)==2 else "provisional_single_band_complex_transform")


@counted_operation
def run(root,plan_path,metadata_path,*,scene=None,pilot=False,radius=64,strategy="geographic",reserve=25_000_000_000):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    require(strategy in ("geographic","reported"),"Unsupported SLC search strategy")
    require(type(radius) is int and 1<=radius<=256,"Search radius must be 1–256 pixels")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    require(not (pilot and scene),"Use either --pilot or an exact --scene")
    if pilot:
        options=[r for r in plan["rows"] if r["product_type"]=="SLC" and r["canonical_observations"]>0]
        require(bool(options),"No SLC pilot available")
        scene=min(options,key=lambda r:(r["canonical_observations"],r["scene_id"]))["scene_id"]
    mp,mr,selected,models,_=sg.load(root,plan,metadata_path,scene)
    cp=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"]+(["position_evidence.parquet"] if strategy=="geographic" else []))
    cr=ref(root,cp)
    obs={r["observation_id"]:r for r in pq.read_table(cp/"observations.parquet").to_pylist()}
    positions=defaultdict(list)
    if strategy=="geographic":
        for r in pq.read_table(cp/"position_evidence.parquet",filters=[("kind","=","sar_center")]).to_pylist():
            positions[r["observation_id"]].append(r)
    chips=defaultdict(list);rows_by=defaultdict(list);complete={}
    tables={k:[] for k in SPECS}
    for c in pq.read_table(cp/"rasters.parquet",filters=[("kind","=","native"),("representation","=","Patch")]).to_pylist():
        o=obs[c["observation_id"]];sid=o["scene_id"]
        if sid in selected:chips[sid].append(c)
    scratch=directory(root,"enhancements","sentinel1",create=True)
    def base(sid,c):
        return dict(scene_id=sid,observation_id=c["observation_id"],raster_id=c["raster_id"],chip_sha256=c["sha256"],
                    native_channel_count=c["channel_count"],native_polarization=c.get("polarization"))
    by_scene=defaultdict(list)
    for key,(m,burst,grid) in models.items():by_scene[key[0]].append((m,burst,grid))
    for sid,(p,cat) in progress(sorted(selected.items()),desc="Register canonical SLC scenes",report_each=True):
        source=sorted(by_scene[sid],key=lambda q:q[0]["measurement_path"])
        swaths={m["swath"] for m,_,_ in source};actual={(m["swath"],m["polarization"]) for m,_,_ in source}
        complete[sid]=bool(swaths) and None not in swaths and len(actual)==len(source) and actual=={(w,pol) for w in swaths for pol in p["polarizations"]} and cat["status"]=="eligible"
        for m,burst,grid in progress(source,desc="SLC "+sid[-4:]+" measurement groups"):
            mb={k:m[k] for k in ("measurement_path","measurement_sha256","polarization","swath")}
            group=dict(scene_id=sid,annotation_sha256=m["annotation_sha256"],**mb,rasters=len(chips[sid]),scored_candidates=0)
            records=[];window_records=[];prior_records=[]
            inverse=ig.TimeInverse(grid) if strategy=="geographic" and grid is not None else None
            if inverse is not None:
                group.update(inverse_cells=len(inverse.cells),inverse_skipped_cells=inverse.skipped_cells)
            try:
                require(cat["status"]=="eligible" and burst is not None,"Source eligibility or burst geometry unavailable")
                if chips[sid]:
                    with reg.measurement_array(root,bulk._product(p,cat),m,scratch,reserve,complex_source=True) as a:
                        for c in progress(sorted(chips[sid],key=lambda c:c["raster_id"]),desc=m["swath"]+" "+m["polarization"]):
                            b=dict(**base(sid,c),**mb)
                            try:
                                ev=json.loads(obs[c["observation_id"]]["evidence_json"]);cx,cy=ev.get("center_x"),ev.get("center_y")
                                if type(cx) not in (int,float) or not math.isfinite(cx):cx=None
                                if type(cy) not in (int,float) or not math.isfinite(cy):cy=None
                                chip=read_chip(root,c)
                                pos=reported_position(positions[c["observation_id"]])
                                priors=propose_windows(burst,inverse,pos,cx,cy,strategy)
                                prior_records.extend(dict(**b,**r) for r in priors)
                                selected_rows,window_rows=compare_windows(a,chip,burst,priors,cx,cy,radius)
                                records.extend(dict(**b,**r) for r in selected_rows)
                                window_records.extend(dict(**b,**r) for r in window_rows)
                            except (OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError) as exc:
                                records.append(dict(**b,status="native_raster_review",error=str(exc)[:240]))
                group.update(status="source_measurement_opened" if chips[sid] else "no_native_patch_rasters",
                             scored_candidates=sum(r.get("ncc") is not None for r in records))
            except (OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError,zipfile.BadZipFile) as exc:
                complete[sid]=False;group.update(status="source_measurement_review",error=str(exc)[:240])
                records=[dict(**base(sid,c),**mb,status="source_measurement_review",error=group["error"]) for c in chips[sid]]
            tables["source_groups"].append(group)
            tables["window_comparisons"].extend(window_records)
            tables["search_priors"].extend(prior_records)
            for row in records:rows_by[row["raster_id"]].append(row)
            tables["registrations"].extend(records)
    for sid in sorted(chips):
        for c in sorted(chips[sid],key=lambda r:r["raster_id"]):
            b=base(sid,c);rows=rows_by[c["raster_id"]]
            chosen,status=select(rows,c["channel_count"],complete[sid])
            evidence=dict(**b,expected_native_components=len({(r["native_channel_index"],r["native_component"]) for r in rows if "native_channel_index" in r}),
                          compared_hypotheses=sum(r.get("ncc") is not None for r in rows),
                          high_hypotheses=sum(r["status"]=="provisional_high_concordance" for r in rows),selected_bands=len(chosen),status=status)
            tables["raster_evidence"].append(evidence)
            for i,q in chosen:
                m,burst,grid=models[sid,i["measurement_path"]]
                t=dict(**b,**{k:i[k] for k in ("measurement_path","measurement_sha256","polarization","swath","source_x0","source_y0","orientation")},
                    native_i_channel=i["native_channel_index"],native_q_channel=q["native_channel_index"],width_px=i["chip_width"],height_px=i["chip_height"],
                    i_ncc=i["ncc"],q_ncc=q["ncc"],**geo.affine(i),status="provisional_slc_pixel_transform")
                tables["transforms"].append(t)
                w,h=t["width_px"],t["height_px"]
                for kind,x,y in (("chip_center",(w-1)/2,(h-1)/2),("upper_left_center",0.,0.),("upper_right_center",w-1.,0.),("lower_left_center",0.,h-1.),("lower_right_center",w-1.,h-1.)):
                    sx,sy=geo.source_xy(t,x,y)
                    point=sg.locate(burst,grid,sx,sy)
                    tables["coordinates"].append(dict(**b,**{k:t[k] for k in ("measurement_path","measurement_sha256","polarization","swath")},point_kind=kind,
                                                      chip_x=x,chip_y=y,source_x=sx,source_y=sy,**point))
                    if kind=="chip_center":
                        tables["center_residuals"].append(sd.center_row(b,t,i,q,point,reported_position(positions[c["observation_id"]])))
    tables["scene_offsets"]=sd.summarize(tables["center_residuals"])
    require(ref(root,mp)==mr and ref(root,cp)==cr,"Registration parent changed")
    summary=dict(selected_slc_products=len(selected),selected_scene=scene,search_strategy=strategy,
        search_prior_candidates=sum(r.get("prior_center_x") is not None for r in tables["search_priors"]),
        window_comparisons_scored=sum(r.get("ncc") is not None for r in tables["window_comparisons"]),native_rasters=len(tables["raster_evidence"]),source_measurements=len(tables["source_groups"]),
        source_measurements_opened=sum(r["status"]=="source_measurement_opened" for r in tables["source_groups"]),
        scored_candidates=sum(r.get("ncc") is not None for r in tables["registrations"]),high_concordance_candidates=sum(r["status"]=="provisional_high_concordance" for r in tables["registrations"]),
        rasters_with_transform_candidates=sum(r["selected_bands"]>0 for r in tables["raster_evidence"]),pixel_transform_candidates=len(tables["transforms"]),
        geolocation_candidates=sum(r["status"]=="slc_time_grid_interpolation_candidate" for r in tables["coordinates"]),
        coordinates_review=sum(r["status"]!="slc_time_grid_interpolation_candidate" for r in tables["coordinates"]),
        exact_complex_transforms=sum(r["status"]=="exact_complex_center_candidate" for r in tables["center_residuals"]),
        source_complete_scenes=sum(complete.values()),source_review_scenes=len(complete)-sum(complete.values()),
        consistent_swath_offset_candidates=sum(r["scope"]=="swath" and r["status"]=="consistent_exact_translation_candidate" for r in tables["scene_offsets"]),
        consistent_burst_offset_candidates=sum(r["scope"]=="burst" and r["status"]=="consistent_exact_translation_candidate" for r in tables["scene_offsets"]),
        verified_registrations=0,labels_transferred=0)
    for field in ("reported_to_grid_m","band_center_separation_m"):
        values=[r[field] for r in tables["center_residuals"] if r.get(field) is not None]
        summary[field+"_count"]=len(values)
        summary[field+"_median"]=float(np.median(values)) if values else None
        summary[field+"_max"]=max(values) if values else None
    summary.update({"prior_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["search_priors"]).items())})
    summary.update({"component_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["registrations"]).items())})
    summary.update({"raster_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["raster_evidence"]).items())})
    return snapshots.publish(root,("enhancements","sentinel1","slc_registration"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,canonical=cr,selected_scene=scene,search_strategy=strategy,search_radius_px=radius,policy=POLICY),
        SPECS,tables,summary,csv_tables=tuple(SPECS))
