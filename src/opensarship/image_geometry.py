"""Offline, metadata-only candidate geographic-to-native-raster transformation.

Fit no vessel heading/course/manual orientation labels. Control points are the
author's SAR center pixel/lat/lon pairs, not independent surveyed GCPs.
Candidate labels remain separate from VQA until source-raster registration
and geometric conventions receive explicit scientific acceptance.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import math
import tempfile

import numpy as np
import pandas as pd
import scipy
from scipy.spatial import ConvexHull, QhullError

from . import acquisition as acq
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import (SCHEMA as INPUT_SCHEMA, digest, latest_partition, plain,
                            read_partition, require, verify_manifest, write_json, read_json)

VERSION="0.1.0"
SCHEMA="opensarship-image-geometry-candidates-v1"
POLICY={"neighbors":24,"inner_neighbors":12,"minimum_neighbors":13,
        "radius_m":30000.,"max_condition":20.,"max_target_error_px":3.,
        "max_median_loo_error_px":2.,"max_p90_loo_error_px":5.,
        "max_scale_relative_error":0.25,"max_axis_cosine":0.20,
        "max_inner_outer_direction_error_deg":5.,"max_corner_direction_error_deg":15.,
        "corner_min_controls":8,"corner_min_margin_m":2000.,
        "corner_max_median_error_m":15000.}
FIELDS=("center_x","center_y","sar_latitude","sar_longitude","sar_north_direction_deg",
        "sar_chip_direction_deg","metadata_raster_width_px","metadata_raster_height_px",
        "range_pixel_spacing_m","azimuth_pixel_spacing_m","sar_incidence_angle_deg",
        "metadata_first_near_lat_deg","metadata_first_near_long_deg",
        "metadata_first_far_lat_deg","metadata_first_far_long_deg",
        "metadata_last_near_lat_deg","metadata_last_near_long_deg",
        "metadata_last_far_lat_deg","metadata_last_far_long_deg")
CORNERS=("first_near","first_far","last_near","last_far")
STAT_KEYS=("observations","valid_controls","candidate_geometry","grd_candidates","slc_candidates",
           "corner_models_resolved","corner_controls_available","compatible_images",
           "candidate_heading_images","candidate_course_images","north_available",
           "manual_heading_comparisons","manual_heading_median_error_deg",
           "manual_heading_median_axial_error_deg","north_metadata_median_error_deg",
           "north_metadata_median_reflected_error_deg","candidate_median_target_error_px",
           "candidate_median_loo_error_px","candidate_median_p90_loo_error_px",
           "candidate_median_corner_direction_error_deg")
REASONS=("invalid_control","missing_spacing","too_few_neighbors","outside_control_hull",
         "ill_conditioned","control_residual","scale_or_axis_mismatch","unstable_jacobian",
         "corner_unverified","corner_disagreement","slc_frame_unverified","candidate")


def number(value):
    value=plain(value)
    return float(value) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else None


def valid_angle(value):
    value=number(value)
    return value if value is not None and 0<=value<360 else None


def circular_error(a,b):
    return abs((a-b+180)%360-180)


def ecef(lat,lon):
    """WGS84 ellipsoid at zero height; sufficient for local sea-surface EN."""
    lat,lon=np.deg2rad(lat),np.deg2rad(lon)
    e2=6.6943799901413165e-3
    n=6378137./np.sqrt(1-e2*np.sin(lat)**2)
    return np.stack((n*np.cos(lat)*np.cos(lon),n*np.cos(lat)*np.sin(lon),
                     n*(1-e2)*np.sin(lat)),axis=-1)


def en_basis(lat,lon):
    p,l=map(math.radians,(lat,lon))
    return np.array([[-math.sin(l),math.cos(l),0.],
                     [-math.sin(p)*math.cos(l),-math.sin(p)*math.sin(l),math.cos(p)]])


def geographic_to_image(bearing,jacobian):
    """J maps [pixel-right, pixel-down] to [east meters, north meters].
    Invert it for a geographic unit vector; handles reflections and anisotropy.
    """
    j=np.asarray(jacobian,dtype=float)
    if j.shape!=(2,2) or not np.isfinite(j).all() or abs(np.linalg.det(j))<1e-12:
        raise ValueError("Singular or invalid pixel-to-EN Jacobian")
    if valid_angle(bearing) is None:
        raise ValueError("Invalid geographic bearing")
    b=math.radians(bearing)
    dx,dy=np.linalg.solve(j,[math.sin(b),math.cos(b)])
    angle=math.degrees(math.atan2(dx,-dy))%360
    return 0. if angle>=360 else angle


def control(row):
    x,y,lat,lon=[number(row.get(k)) for k in FIELDS[:4]]
    w,h=[number(row.get(k)) for k in ("metadata_raster_width_px","metadata_raster_height_px")]
    if any(v is None for v in (x,y,lat,lon,w,h)) or w<=1 or h<=1 or not (0<=x<=w and 0<=y<=h and -90<lat<90 and -180<=lon<=180):
        return None
    return x,y,lat,lon


def sampling(row):
    r,a,i=[number(row.get(k)) for k in ("range_pixel_spacing_m","azimuth_pixel_spacing_m","sar_incidence_angle_deg")]
    if r is None or a is None or r<=0 or a<=0:
        return None
    if row.get("product_type")=="SLC":
        if i is None or not 0<i<90: return None
        r/=math.sin(math.radians(i))
    elif row.get("product_type")!="GRD":
        return None
    return np.array([r,a])


def corner_grid(row):
    vals=[]
    for side in CORNERS:
        lat,lon=[number(row.get(f"metadata_{side}_{axis}_deg")) for axis in ("lat","long")]
        if lat is None or lon is None or not (-90<lat<90 and -180<=lon<=180): return None
        vals.append((lat,lon))
    return ecef(np.array(vals)[:,0],np.array(vals)[:,1])


def orient_uv(xy,w,h,orientation):
    uv=np.asarray(xy,dtype=float)/[w-1,h-1]
    swap,flip_x,flip_y=orientation
    if swap: uv=uv[...,::-1]
    if flip_x: uv[...,0]=1-uv[...,0]
    if flip_y: uv[...,1]=1-uv[...,1]
    return uv


def bilinear(corners,uv):
    u,v=np.asarray(uv).T
    weights=np.stack(((1-u)*(1-v),u*(1-v),(1-u)*v,u*v),axis=-1)
    return weights@corners


def corner_model(rows,coords,xyz):
    """Use independent SAR center positions to choose among eight corner orders.
    Coarse bilinear ECEF interpolation is a directional check, not a GCP model.
    """
    if len(coords)<POLICY["corner_min_controls"]: return None
    row=rows[0]
    c=corner_grid(row)
    w,h=number(row.get("metadata_raster_width_px")),number(row.get("metadata_raster_height_px"))
    if c is None or w is None or h is None or w<=1 or h<=1: return None
    # Refuse inconsistent scene dimensions/corner metadata rather than mixing grids.
    for item in rows[1:]:
        other=corner_grid(item)
        if other is None or not np.array_equal(c,other) or number(item.get("metadata_raster_width_px"))!=w or number(item.get("metadata_raster_height_px"))!=h:
            return None
    scores=[]
    for swap in (False,True):
        for fx in (False,True):
            for fy in (False,True):
                orientation=(swap,fx,fy)
                estimate=bilinear(c,orient_uv(coords,w,h,orientation))
                # Chord curvature affects absolute ECEF residual; use tangent EN.
                delta=estimate-xyz
                errors=[np.linalg.norm(en_basis(*control(row)[2:])@d) for row,d in zip(rows,delta)]
                scores.append((float(np.median(errors)),orientation))
    scores.sort()
    best,second=scores[:2]
    if best[0]>POLICY["corner_max_median_error_m"] or second[0]-best[0]<POLICY["corner_min_margin_m"]:
        return None
    return {"corners":c,"w":w,"h":h,"orientation":best[1],"median_error_m":best[0],"margin_m":second[0]-best[0]}


def corner_jacobian(model,xy,basis):
    def pos(p):
        return bilinear(model["corners"],orient_uv(p,model["w"],model["h"],model["orientation"]))
    x,y=xy
    return basis@np.column_stack(((pos([x+1,y])-pos([x-1,y]))/2,
                                 (pos([x,y+1])-pos([x,y-1]))/2))


def fit_local(offsets,en,scale):
    """Fit affine derivative using normalized metric offsets; analytical LOO residuals."""
    x=np.column_stack((np.ones(len(offsets)),offsets*scale))
    # Normalize by neighborhood size to avoid mixing dimensionless and meter scales.
    length=max(1.,float(np.max(np.linalg.norm(offsets*scale,axis=1))))
    x[:,1:]/=length
    if np.linalg.matrix_rank(x)!=3 or np.linalg.cond(x)>POLICY["max_condition"]: return None
    coeff=np.linalg.lstsq(x,en,rcond=None)[0]
    j=(coeff[1:,:].T/length)*scale[None,:]
    if not np.isfinite(j).all() or abs(np.linalg.det(j))<1e-12: return None
    hat=np.sum(x*np.linalg.pinv(x).T,axis=1)
    if np.any(hat>=.999): return None
    residual=(en-x@coeff)/(1-hat[:,None])
    # Express residuals in native pixel units via the fitted inverse.
    pixel_res=np.linalg.norm(np.linalg.solve(j,residual.T).T,axis=1)
    return j,coeff[0],float(np.median(pixel_res)),float(np.percentile(pixel_res,90))


def estimate(row,xy,latlon,neighbors,neighbor_xyz,model):
    """Per-observation held-out target center; local fits must agree and pass gates."""
    scale=sampling(row)
    if scale is None: return "missing_spacing",{}
    if len(neighbors)<POLICY["minimum_neighbors"]: return "too_few_neighbors",{}
    offset=neighbors-xy
    try:
        hull=ConvexHull(offset*scale)
    except QhullError:
        return "outside_control_hull",{}
    if np.any(hull.equations[:,-1]>1e-6): return "outside_control_hull",{}
    basis=en_basis(*latlon)
    en=(neighbor_xyz-ecef(*latlon))@basis.T
    fit=fit_local(offset,en,scale)
    if fit is None: return "ill_conditioned",{}
    j,intercept,med,p90=fit
    error=float(np.linalg.norm(np.linalg.solve(j,intercept)))
    result={"target_error_px":error,"median_loo_error_px":med,"p90_loo_error_px":p90,
            "neighbor_count":len(neighbors),"j_east_per_x":float(j[0,0]),"j_east_per_y":float(j[0,1]),
            "j_north_per_x":float(j[1,0]),"j_north_per_y":float(j[1,1])}
    residual_failed=error>POLICY["max_target_error_px"] or med>POLICY["max_median_loo_error_px"] or p90>POLICY["max_p90_loo_error_px"]
    def reject(reason):
        return ("control_residual" if residual_failed else reason),result
    lengths=np.linalg.norm(j,axis=0)
    cosine=abs(float(np.dot(j[:,0],j[:,1])/np.prod(lengths)))
    if np.any(abs(lengths/scale-1)>POLICY["max_scale_relative_error"]) or cosine>POLICY["max_axis_cosine"]:
        return reject("scale_or_axis_mismatch")
    inner=fit_local(offset[:POLICY["inner_neighbors"]],en[:POLICY["inner_neighbors"]],scale)
    if inner is None: return reject("unstable_jacobian")
    def agreement(a,b):
        if np.sign(np.linalg.det(a))!=np.sign(np.linalg.det(b)): return 180.
        return max(circular_error(geographic_to_image(bearing,a),geographic_to_image(bearing,b)) for bearing in (0,90,180,270))
    stable=agreement(j,inner[0])
    result["inner_outer_direction_error_deg"]=stable
    if stable>POLICY["max_inner_outer_direction_error_deg"]: return reject("unstable_jacobian")
    if model is None: return reject("corner_unverified")
    cj=corner_jacobian(model,xy,basis)
    if abs(np.linalg.det(cj))<1e-12: return reject("corner_unverified")
    mismatch=agreement(j,cj)
    result["corner_direction_error_deg"]=mismatch
    if mismatch>POLICY["max_corner_direction_error_deg"]: return reject("corner_disagreement")
    result["flag_angular_checks_passed"]=True
    if residual_failed: return "control_residual",result
    # SLC swath/burst raster mapping is not established by an approximate
    # ground-projected affine model, even if local control points agree.
    if row.get("product_type")=="SLC": return "slc_frame_unverified",result
    result["candidate_north_image_deg"]=geographic_to_image(0,j)
    return "candidate",result


def compatible_image_count(row):
    """Shape agreement is necessary, not sufficient, to establish raster orientation."""
    count=0
    for image in row.get("image_records",[]):
        b=image["benchmark"]; g=image.get("geometry") or {}
        if (b["image_representation"]=="Patch_Uint8" and b.get("flag_image_usable") is True
                and g.get("flag_patch_shape_match") is True and g.get("xml_shape_status") in ("extent","extent_plus_one")):
            count+=1
    return count


def analyze(frame):
    """Pool only geographic control coordinates from both partitions.
    No target labels influence geometry or gate selection.
    """
    from .angle_math import bow_orientation
    rows=[plain(r) for r in frame.to_dict("records")]
    groups=defaultdict(list)
    for row in rows: groups[row["scene_id"]].append(row)
    records=[]; scene_reports=[]
    for scene,items in progress(sorted(groups.items()),desc="Estimating local image geometry"):
        usable=[r for r in items if control(r) is not None]
        # Exclude duplicated source pixel positions from fitting, even if same lat/lon.
        multiplicity=Counter(tuple(control(r)[:2]) for r in usable)
        unique=[r for r in usable if multiplicity[tuple(control(r)[:2])]==1]
        coords=np.array([control(r)[:2] for r in unique],dtype=float).reshape(-1,2)
        geo=np.array([control(r)[2:] for r in unique],dtype=float).reshape(-1,2)
        xyz=ecef(geo[:,0],geo[:,1])
        index={r["observation_id"]:i for i,r in enumerate(unique)}
        model=corner_model(unique,coords,xyz) if unique else None
        corner_available=bool(unique and corner_grid(unique[0]) is not None)
        scene_reports.append({"scene_id":scene,"product_type":items[0].get("product_type"),"controls":len(unique),
                              "corner_controls_available":corner_available,"corner_model_resolved":model is not None,
                              "corner_median_error_m":model["median_error_m"] if model else None,
                              "corner_margin_m":model["margin_m"] if model else None,
                              "corner_orientation":list(model["orientation"]) if model else None})
        # Native distance is scaled per query to choose physically nearest
        # neighbors, since SLC sampling can be anisotropic.
        for row in items:
            oid=row["observation_id"]; raw=control(row)
            out={"observation_id":oid,"split":row["split"],"scene_id":scene,"product_type":row.get("product_type"),
                 "status":"invalid_control","compatible_images":0,"candidate_heading_images":0,"candidate_course_images":0,
                 "north_available":number(row.get("sar_north_direction_deg")) is not None}
            if oid not in index or raw is None:
                records.append(out);continue
            scale=sampling(row)
            if scale is None:
                out["status"]="missing_spacing";records.append(out);continue
            xy=np.asarray(raw[:2]);latlon=raw[2:]
            # Deterministic tie handling using stable observation order.
            dist=np.linalg.norm((coords-xy)*scale,axis=1)
            order=np.argsort(dist,kind="stable")
            chosen=[i for i in order if i!=index[oid] and dist[i]<=POLICY["radius_m"]][:POLICY["neighbors"]]
            status,result=estimate(row,xy,latlon,coords[chosen],xyz[chosen],model)
            out.update(status=status,**result)
            if status=="candidate":
                j=np.array([[out["j_east_per_x"],out["j_east_per_y"]],[out["j_north_per_x"],out["j_north_per_y"]]])
                n=out["candidate_north_image_deg"]
                north=number(row.get("sar_north_direction_deg"))
                if north is not None and 0<=north<=360:
                    out["north_metadata_error_deg"]=circular_error(n,north)
                    out["north_metadata_reflected_error_deg"]=circular_error(n,-north)
                # Target labels are examined only AFTER the geometry gates.
                # Never use manual heading residuals to select a transformation.
                if row["reconstruction_record"]["object_status"]=="ship_candidate_not_independently_verified":
                    count=compatible_image_count(row)
                    out["compatible_images"]=count
                    for field,key in (("ais_true_heading_deg","heading"),("ais_course_over_ground_deg","course")):
                        value=valid_angle(row.get(field))
                        if value is not None:
                            out["candidate_ais_image_"+key+"_deg"]=geographic_to_image(value,j)
                            out["candidate_"+key+"_images"]=count
                    # Use TRAIN only for the exploratory label agreement diagnostic.
                    if row["split"]=="train" and "candidate_ais_image_heading_deg" in out:
                        manual=bow_orientation(row)
                        if manual is not None:
                            err=circular_error(manual,out["candidate_ais_image_heading_deg"])
                            out["manual_heading_error_deg"]=err
                            out["manual_heading_axial_error_deg"]=min(err,180-err)
            records.append(out)
    return records,scene_reports


def summarize(records,scenes,field_coverage):
    result={"scene_count":len(scenes),"corner_models_resolved":sum(r["corner_model_resolved"] for r in scenes),
            "corner_controls_available":sum(r["corner_controls_available"] for r in scenes),
            "field_coverage":field_coverage,"partitions":{}}
    for split in ("train","test"):
        rows=[r for r in records if r["split"]==split]
        reasons=Counter(r["status"] for r in rows)
        values={"observations":len(rows),"valid_controls":len(rows)-reasons["invalid_control"],
                "candidate_geometry":reasons["candidate"],
                "grd_candidates":sum(r["status"]=="candidate" and r["product_type"]=="GRD" for r in rows),
                "slc_candidates":sum(r["status"]=="candidate" and r["product_type"]=="SLC" for r in rows),
                "north_available":sum(r["north_available"] for r in rows)}
        for k in ("compatible_images","candidate_heading_images","candidate_course_images"):
            values[k]=sum(r[k] for r in rows)
        for field,key in (("manual_heading_error_deg","manual_heading_median_error_deg"),
                          ("manual_heading_axial_error_deg","manual_heading_median_axial_error_deg"),
                          ("north_metadata_error_deg","north_metadata_median_error_deg"),
                          ("north_metadata_reflected_error_deg","north_metadata_median_reflected_error_deg")):
            v=[r[field] for r in rows if field in r]
            if v: values[key]=float(np.median(v))
            if field=="manual_heading_error_deg": values["manual_heading_comparisons"]=len(v)
        candidates=[r for r in rows if r["status"]=="candidate"]
        for field,key in (("target_error_px","candidate_median_target_error_px"),
                          ("median_loo_error_px","candidate_median_loo_error_px"),
                          ("p90_loo_error_px","candidate_median_p90_loo_error_px"),
                          ("corner_direction_error_deg","candidate_median_corner_direction_error_deg")):
            if candidates: values[key]=float(np.median([r[field] for r in candidates]))
        require(sum(reasons.values())==len(rows),"Geometry coverage mismatch")
        result["partitions"][split]={"metrics":values,"reasons":dict(reasons)}
    return result


def build_geometry(root,input_dir):
    import pyarrow
    import pyarrow.parquet as pq
    root=Path(root); input_dir=Path(input_dir)
    source=verify_manifest(input_dir,INPUT_SCHEMA)
    identity={"schema":SCHEMA,"version":VERSION,"input_identity_sha256":source["identity_sha256"],
              "input_manifest_sha256":sha256_file(input_dir/"manifest.json"),"policy":POLICY,
              "generator_sha256":sha256_file(Path(__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),"pyarrow_version":pyarrow.__version__,
              "numpy_version":np.__version__,"scipy_version":scipy.__version__,"pandas_version":pd.__version__}
    parent=root/"reports/geometry_analysis"/("v"+VERSION)
    parent.mkdir(parents=True,exist_ok=True);dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA);return dest
    frames=[read_partition(input_dir,s)[0] for s in ("train","test")]
    frame=pd.concat(frames,ignore_index=True).sort_values("observation_id")
    require(frame.observation_id.is_unique,"Duplicate control observation")
    coverage={k:int(frame[k].notna().sum()) if k in frame else 0 for k in FIELDS}
    if "orientation_manifest_sha256" in source["identity"]:
        # Filtered partitions are not a new control-point population. Reuse the
        # verified pre-split fit, and attach only partition-dependent diagnostics.
        from .orientation_enhancements import SCHEMA as ORIENTATION_SCHEMA
        matches=[d for d in (root/"enhancements/metadata/vessel_orientation").glob("v*/*")
                 if (d/"manifest.json").is_file() and sha256_file(d/"manifest.json")==source["identity"]["orientation_manifest_sha256"]]
        require(len(matches)==1,"Upstream orientation manifest unavailable")
        verify_manifest(matches[0],ORIENTATION_SCHEMA)
        raw=pq.read_table(matches[0]/"geometry_candidates.parquet").to_pylist()
        lookup={r["observation_id"]:plain(r) for r in raw}
        require(len(raw)==len(lookup),"Duplicate upstream geometry observations")
        scenes=read_json(matches[0]/"scene_diagnostics.json")
        records=[]
        from .angle_math import bow_orientation
        for row in frame.to_dict("records"):
            row=plain(row);g=dict(lookup[row["observation_id"]])
            require(g["scene_id"]==row["scene_id"],"Upstream geometry scene differs")
            g["split"]=row["split"]
            for key in ("manual_heading_error_deg","manual_heading_axial_error_deg"): g.pop(key,None)
            if g["status"]=="candidate":
                count=compatible_image_count(row)
                g["compatible_images"]=count
                for key in ("heading","course"):
                    g["candidate_"+key+"_images"]=count if g.get("candidate_ais_image_"+key+"_deg") is not None else 0
                h=g.get("candidate_ais_image_heading_deg");m=bow_orientation(row)
                if row["split"]=="train" and h is not None and m is not None:
                    err=circular_error(h,m);g.update(manual_heading_error_deg=err,manual_heading_axial_error_deg=min(err,180-err))
            records.append({k:v for k,v in g.items() if v is not None})
    else:
        records,scenes=analyze(frame)
    require(len(records)==len(frame),"Geometry record count mismatch")
    summary=summarize(records,scenes,coverage)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pd.DataFrame(records).to_parquet(stage/"geometry_candidates.parquet",index=False,compression="zstd")
        require(pq.ParquetFile(stage/"geometry_candidates.parquet").metadata.num_rows==len(frame),"Geometry readback mismatch")
        write_json(stage/"scene_diagnostics.json",scenes)
        write_json(stage/"summary.json",summary)
        from .report_guidance import write_report_guide
        write_report_guide(stage,"geometry",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
                   "candidate_only":True,"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print("Candidate image geometry (not accepted VQA labels):",dest,flush=True)
    for split,v in summary["partitions"].items(): print(split,v["metrics"],flush=True)
    return dest
