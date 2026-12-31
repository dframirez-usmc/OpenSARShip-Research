"""Independent annotation-grid and embedded-versus-POEORB trajectory review.

Matched native annotation knots are diagnostics, not independent ground
control points. Orbit trajectory differences are not vessel geolocation errors.
"""
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import math
import zipfile

import numpy as np

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, enrichment_discovery as discovery, enrichment_inventory as inv, geolocation, metadata, precise_orbits as po, snapshots, spatial_vtor as sv
from .planning import Product

FAMILY=("enhancements","sentinel1","enrichment_geometry")
SCHEMA="opensarship-sentinel1-enrichment-geometry-v1"
POLICY="Matched native line/pixel tie knots; verified annotation Earth Fixed frames; independent ECEF Hermite trajectory comparison, held-out OSV residuals and zero-ellipsoid range-Doppler residuals; no geolocation or label correction."
SPECS={
    "grid_pairs":"pair_id:s scene_id:s scope:s swath:s pol_a:s pol_b:s measurement_a:s measurement_b:s annotation_sha_a:s annotation_sha_b:s knots_a:i knots_b:i matched_knots:i comparable_knots:i unmatched_a:i unmatched_b:i median_separation_m:f p95_separation_m:f max_separation_m:f max_abs_azimuth_delta_s:f max_abs_slant_delta_s:f status:s",
    "grid_knots":"pair_id:s scene_id:s swath:s line:i pixel:i xpath_a:s xpath_b:s annotation_sha_a:s annotation_sha_b:s status:s latitude_a:f longitude_a:f latitude_b:f longitude_b:f azimuth_delta_s:f slant_delta_s:f height_delta_m:f incidence_delta_deg:f separation_m:f",
    "embedded_comparisons":"scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s xpath:s time_utc:s embedded_frame:s asset_id:s eof_sha256:s status:s dx_m:f dy_m:f dz_m:f position_delta_m:f dvx_m_s:f dvy_m_s:f dvz_m_s:f velocity_delta_m_s:f",
    "orbit_holdout":"asset_id:s eof_sha256:s time_utc:s left_utc:s right_utc:s position_residual_m:f velocity_residual_m_s:f",
    "range_doppler_knots":"scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s xpath:s line:i pixel:i azimuth_time_utc:s slant_range_time_s:f above_sea_height_m:f asset_id:s eof_sha256:s status:s zero_ellipsoid_range_residual_m:f zero_ellipsoid_range_rate_m_s:f plus_100m_range_change_m:f minus_100m_range_change_m:f",
    "range_doppler_summary":"scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s asset_id:s knots:i compared_knots:i median_abs_range_residual_m:f p95_abs_range_residual_m:f max_abs_range_residual_m:f max_abs_range_rate_m_s:f status:s",
    "measurement_comparison":"scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s asset_id:s embedded_vectors:i compared_vectors:i max_position_delta_m:f p95_position_delta_m:f max_velocity_delta_m_s:f status:s",
}


def metadata_inputs(root,manifest,roster):
    parents=manifest["identity"]["parents"]
    graph=sv.Component(root,parents["spatial_vtor"]["path"])
    require(graph.ref==parents["spatial_vtor"],"Spatial component lineage differs")
    refs=graph.manifest["identity"]["parents"]["metadata"]+[parents["supplemental_metadata"]]
    # Older canonical metadata components can each include the entire roster.
    # Use the exact per-product component selected by the accepted spatial VTOR.
    allowed=defaultdict(set)
    for p in graph.read("products").to_pylist():allowed[p["metadata_component"]].add(p["scene_id"])
    allowed[parents["supplemental_metadata"]["path"]].update(s["scene_id"] for s in roster if s["scope"]=="supplemental")
    seen=set();products={};meas=defaultdict(list);points=defaultdict(list);vectors=defaultdict(list);actual=[]
    for ref in refs:
        if ref["path"] in seen:continue
        seen.add(ref["path"])
        family=metadata.SUPPLEMENTAL_FAMILY if ref==parents["supplemental_metadata"] else ("enhancements","sentinel1","metadata")
        path=ov.owned(root,ref["path"],family,direct=True)
        schema=read_json(path/"manifest.json")["schema"]
        ids=allowed[ref["path"]]
        require(schema in (*metadata.SUPPORTED_SCHEMAS,metadata.SUPPLEMENTAL_SCHEMA)
            and ov.ref(root,path)==ref,"Source metadata reference differs")
        bulk._plain_manifest(path,schema)
        actual.append(ref)
        for p in sv.rows(path,"products"):
            if p["scene_id"] not in ids:continue
            require(p["scene_id"] not in products,"Duplicate metadata scene")
            products[p["scene_id"]]=p
        for m in sv.rows(path,"measurements"):
            if m["scene_id"] in ids:meas[m["scene_id"]].append(m)
        for p in sv.rows(path,"geolocation_points"):
            if p["scene_id"] in ids:points[p["scene_id"],p["measurement_path"]].append(p)
        for r in sv.rows(path,"orbit_vectors"):
            if r["scene_id"] in ids:vectors[r["scene_id"],r["measurement_path"]].append(r)
    require(set(products)=={s["scene_id"] for s in roster} and all(products[s["scene_id"]]["uuid"]==s["uuid"] for s in roster),"Metadata product roster differs")
    for sid,ms in meas.items():
        require(len(ms)==len({m["measurement_path"] for m in ms}),"Duplicate metadata measurement")
        for m in ms:
            key=sid,m["measurement_path"]
            require(all(r["member_path"]==m["annotation_path"] and r["member_sha256"]==m["annotation_sha256"]
                for r in points[key]+vectors[key]),"Annotation field provenance differs")
    return actual,products,meas,points,vectors


def difference(a,b,k):
    return None if a[k] is None or b[k] is None else float(b[k]-a[k])


def time_difference(a,b,k):
    return None if not a[k] or not b[k] else (inv.utc(b[k])-inv.utc(a[k])).total_seconds()


def percentile(vals,p):
    return float(np.percentile(vals,p)) if len(vals) else None


def maximum(vals):
    return float(max(vals)) if len(vals) else None


def grid_comparison(source,a,b,pa,pb):
    """Preserve both provenance paths and compare only exact knot indices."""
    sid=source["scene_id"];swath=a["swath"]
    pair=digest(["annotation-grid-pair",sid,a["measurement_path"],b["measurement_path"],a["annotation_sha256"],b["annotation_sha256"]])
    def knot_index(rows):
        result={(r["line"],r["pixel"]):r for r in rows if r["line"] is not None and r["pixel"] is not None}
        require(len(result)==len(rows),"Duplicate or missing geolocation knot index")
        return result
    ka,kb=knot_index(pa),knot_index(pb)
    rows=[]
    ok={"present","slc_terminal_boundary_support"}
    for line,pixel in sorted(ka.keys()&kb.keys()):
        x,y=ka[line,pixel],kb[line,pixel]
        comparable=(x["status"] in ok and y["status"] in ok and all(r[k] is not None and math.isfinite(r[k])
                    for r in (x,y) for k in ("latitude","longitude")) and all(-90<=r["latitude"]<=90 and -180<=r["longitude"]<=180 for r in (x,y)))
        rows.append(dict(pair_id=pair,scene_id=sid,swath=swath,line=line,pixel=pixel,xpath_a=x["xpath"],xpath_b=y["xpath"],
            annotation_sha_a=x["member_sha256"],annotation_sha_b=y["member_sha256"],status="matched_knot_diagnostic" if comparable else "knot_review",
            latitude_a=x["latitude"],longitude_a=x["longitude"],latitude_b=y["latitude"],longitude_b=y["longitude"],
            azimuth_delta_s=time_difference(x,y,"azimuth_time_utc"),slant_delta_s=difference(x,y,"slant_range_time_s"),
            height_delta_m=difference(x,y,"height_m"),incidence_delta_deg=difference(x,y,"incidence_deg"),
            separation_m=geolocation.distance_m((x["latitude"],x["longitude"]),(y["latitude"],y["longitude"])) if comparable else None))
    vals=[r["separation_m"] for r in rows if r["separation_m"] is not None]
    az=[abs(r["azimuth_delta_s"]) for r in rows if r["azimuth_delta_s"] is not None]
    sl=[abs(r["slant_delta_s"]) for r in rows if r["slant_delta_s"] is not None]
    return dict(pair_id=pair,scene_id=sid,scope=source["scope"],swath=swath,pol_a=a["polarization"],pol_b=b["polarization"],
        measurement_a=a["measurement_path"],measurement_b=b["measurement_path"],annotation_sha_a=a["annotation_sha256"],annotation_sha_b=b["annotation_sha256"],
        knots_a=len(pa),knots_b=len(pb),matched_knots=len(rows),comparable_knots=len(vals),unmatched_a=len(ka.keys()-kb.keys()),
        unmatched_b=len(kb.keys()-ka.keys()),median_separation_m=percentile(vals,50),p95_separation_m=percentile(vals,95),max_separation_m=maximum(vals),
        max_abs_azimuth_delta_s=maximum(az),max_abs_slant_delta_s=maximum(sl),
        status="matched_grid_diagnostic" if len(vals)==len(pa)==len(pb) and len(vals)>0 else "partial_grid_review"),rows


WGS84_A=6378137.
WGS84_E2=6.6943799901413165e-3
C=299792458.


def ecef(latitude,longitude,ellipsoid_height):
    """WGS84 geodetic degrees and explicit ellipsoidal height, metres."""
    require(-90<=latitude<=90 and -180<=longitude<=180 and all(math.isfinite(x) for x in (latitude,longitude,ellipsoid_height)),"Invalid geodetic coordinate")
    phi,lam=map(math.radians,(latitude,longitude))
    n=WGS84_A/math.sqrt(1-WGS84_E2*math.sin(phi)**2)
    return np.array([(n+ellipsoid_height)*math.cos(phi)*math.cos(lam),(n+ellipsoid_height)*math.cos(phi)*math.sin(lam),
                     (n*(1-WGS84_E2)+ellipsoid_height)*math.sin(phi)])


def range_doppler_residual(lat,lon,tau,position,velocity):
    """Stationary Earth-fixed point, uncorrected zero-ellipsoid diagnostic.

    The annotation height is above sea level, not a verified ellipsoid height.
    Do not apply it as h. Report +/-100 m sensitivity only, not an error bound.
    No antenna phase-centre, atmospheric, ETAD or geoid corrections are applied.
    """
    require(math.isfinite(tau) and tau>0,"Invalid two-way range time")
    d=position-ecef(lat,lon,0.);r=float(np.linalg.norm(d))
    require(r>0,"Degenerate satellite/ground geometry")
    return dict(zero_ellipsoid_range_residual_m=r-C*tau/2,
        zero_ellipsoid_range_rate_m_s=float(np.dot(d,velocity)/r),
        plus_100m_range_change_m=float(np.linalg.norm(position-ecef(lat,lon,100.)))-r,
        minus_100m_range_change_m=float(np.linalg.norm(position-ecef(lat,lon,-100.)))-r)


def range_doppler_rows(tables,s,m,points,aid,sha,orbit):
    rows=[]
    empty={k:None for k in ("zero_ellipsoid_range_residual_m","zero_ellipsoid_range_rate_m_s","plus_100m_range_change_m","minus_100m_range_change_m")}
    for q in points:
        values=empty
        if q["status"] not in ("present","slc_terminal_boundary_support") or not q["azimuth_time_utc"] or any(q[k] is None for k in ("latitude","longitude","slant_range_time_s")):status="annotation_knot_review"
        elif orbit is None:status="no_verified_precise_orbit"
        else:
            try:
                result=orbit.evaluate(inv.utc(q["azimuth_time_utc"]))
                if result is None:status="precise_interpolation_support_review"
                else:
                    values=range_doppler_residual(q["latitude"],q["longitude"],q["slant_range_time_s"],*result)
                    status="zero_ellipsoid_diagnostic"
            except (ValueError,TypeError):status="range_doppler_input_review"
        rows.append(dict(scene_id=s["scene_id"],scope=s["scope"],measurement_path=m["measurement_path"],polarization=m["polarization"],swath=m["swath"],
            annotation_sha256=m["annotation_sha256"],xpath=q["xpath"],line=q["line"],pixel=q["pixel"],
            azimuth_time_utc=q["azimuth_time_utc"],slant_range_time_s=q["slant_range_time_s"],above_sea_height_m=q["height_m"],asset_id=aid,eof_sha256=sha,status=status,**values))
    tables["range_doppler_knots"].extend(rows)
    vals=[abs(r["zero_ellipsoid_range_residual_m"]) for r in rows if r["status"]=="zero_ellipsoid_diagnostic"]
    rates=[abs(r["zero_ellipsoid_range_rate_m_s"]) for r in rows if r["status"]=="zero_ellipsoid_diagnostic"]
    tables["range_doppler_summary"].append(dict(scene_id=s["scene_id"],scope=s["scope"],measurement_path=m["measurement_path"],polarization=m["polarization"],swath=m["swath"],
        annotation_sha256=m["annotation_sha256"],asset_id=aid,knots=len(rows),compared_knots=len(vals),median_abs_range_residual_m=percentile(vals,50),
        p95_abs_range_residual_m=percentile(vals,95),max_abs_range_residual_m=maximum(vals),max_abs_range_rate_m_s=maximum(rates),
        status="zero_ellipsoid_diagnostic" if vals else "no_comparable_knots"))


def compare_vector(v,frame,orbit):
    empty={k:None for k in ("dx_m","dy_m","dz_m","position_delta_m","dvx_m_s","dvy_m_s","dvz_m_s","velocity_delta_m_s")}
    if frame!="Earth Fixed":return dict(empty,status="embedded_frame_review")
    if v["status"]!="present" or not v["time_utc"]:return dict(empty,status="embedded_vector_review")
    if orbit is None:return dict(empty,status="no_verified_precise_orbit")
    t=inv.utc(v["time_utc"]);result=orbit.evaluate(t)
    if result is None:return dict(empty,status="precise_interpolation_support_review")
    p,u=result
    dp=p-np.asarray([v[f"position_{k}_m"] for k in "xyz"])
    dv=u-np.asarray([v[f"velocity_{k}_m_s"] for k in "xyz"])
    return dict(zip(("dx_m","dy_m","dz_m","position_delta_m","dvx_m_s","dvy_m_s","dvz_m_s","velocity_delta_m_s"),
        [*map(float,dp),float(np.linalg.norm(dp)),*map(float,dv),float(np.linalg.norm(dv))]),status="trajectory_comparison_candidate")


def embedded_frames(raw,m,vs):
    require(hashlib.sha256(raw).hexdigest()==m["annotation_sha256"],"Annotation XML hash differs")
    xml=metadata.parse_xml(raw)
    nodes=metadata.locate(xml,"generalAnnotation/orbitList/orbit")
    base=metadata.provenance(m["scene_id"],m["measurement_path"],m["annotation_path"],m["annotation_sha256"])
    reread=metadata.orbit_rows(xml,base)
    require(reread==vs and len(nodes)==len(vs),"Embedded orbit metadata readback differs")
    return {v["xpath"]:metadata.value(n,"frame","text") for n,v in zip(nodes,vs)}


def holdout(aid,sha,orbit):
    """Deterministically sample at most 128 interior OSVs; not absolute accuracy."""
    n=len(orbit.rows)
    if n<3:return []
    indices=sorted(set(map(int,np.linspace(1,n-2,min(128,n-2)))))
    result=[]
    for j in indices:
        i,k=j-1,j+1
        t=orbit.times[j]
        dt=(orbit.times[k]-orbit.times[i]).total_seconds()
        status,_,_,_=orbit.coverage(orbit.times[i],orbit.times[k])
        if status!="nominal_bracketed" or dt>po.MAX_GAP:continue
        p,v=po.hermite(orbit.position[i],orbit.velocity[i],orbit.position[k],orbit.velocity[k],dt,(t-orbit.times[i]).total_seconds())
        result.append(dict(asset_id=aid,eof_sha256=sha,time_utc=inv.iso(t),left_utc=inv.iso(orbit.times[i]),right_utc=inv.iso(orbit.times[k]),
            position_residual_m=float(np.linalg.norm(p-orbit.position[j])),velocity_residual_m_s=float(np.linalg.norm(v-orbit.velocity[j]))))
    return result


def open_orbits(root,orbit_path,inventory_ref):
    path=ov.owned(root,orbit_path,po.FAMILY,direct=True)
    m=bulk._plain_manifest(path,po.SCHEMA)
    require(m["identity"]["parents"]==dict(inventory=inventory_ref,policy=po.POLICY),"Precise orbit component lineage differs")
    assets={r["asset_id"]:r for r in sv.rows(path,"orbit_assets")}
    # Rehash retained bytes and independently parse the EOF; no network.
    inventory_path=root/inventory_ref["path"]
    candidates={r["asset_id"]:r for r in sv.rows(inventory_path,"product_inventory")}
    orbit_byid={};sha={}
    for aid,a in assets.items():
        if a["status"]!="locally_verified_eof":continue
        r,rows=po.verify(directory(root,"downloads","sentinel1","enrichment","poeorb",a["uuid"]),candidates[aid],inventory_ref)
        require(r["receipt_sha256"]==a["receipt_sha256"] and r["payload"]["eof_sha256"]==a["eof_sha256"],"Orbit receipt differs from component")
        orbit_byid[aid]=po.Orbit(r["payload"],rows);sha[aid]=a["eof_sha256"]
    source={r["scene_id"]:r for r in sv.rows(path,"source_orbits")}
    return ov.ref(root,path),orbit_byid,sha,source


@counted_operation
def run(root,inventory,*,orbit_path=None):
    root=acq.filesystem_root(Path(root))
    p,manifest,roster,_,_=discovery.open_inventory(root,inventory)
    refs,products,meas,points,vectors=metadata_inputs(root,manifest,roster)
    parent=ov.ref(root,p)
    ref=None;orbits={};sha={};source_orbits={}
    if orbit_path is not None:
        ref,orbits,sha,source_orbits=open_orbits(root,orbit_path,parent)
        require(set(source_orbits)=={s["scene_id"] for s in roster},"Orbit source roster differs")
    tables={k:[] for k in SPECS}
    for s in progress(roster,total=len(roster),desc="Annotation geometry",quiet=True):
        sid=s["scene_id"];ms=sorted(meas[sid],key=lambda m:m["measurement_path"])
        if s["product_type"]=="SLC":
            swaths=defaultdict(list)
            for m in ms:swaths[m["swath"]].append(m)
            for sw,group in sorted(swaths.items(),key=lambda x:str(x[0])):
                if len(group)!=2 or {m["polarization"] for m in group} not in ({"VV","VH"},{"HH","HV"}):continue
                a,b=sorted(group,key=lambda m:m["polarization"])
                try:
                    pair,rows=grid_comparison(s,a,b,points[sid,a["measurement_path"]],points[sid,b["measurement_path"]])
                except ValueError:
                    # Preserve a review row rather than choosing a duplicated knot.
                    pair=dict(pair_id=digest([sid,sw,a["measurement_path"],b["measurement_path"]]),scene_id=sid,scope=s["scope"],swath=sw,
                        pol_a=a["polarization"],pol_b=b["polarization"],measurement_a=a["measurement_path"],measurement_b=b["measurement_path"],
                        annotation_sha_a=a["annotation_sha256"],annotation_sha_b=b["annotation_sha256"],knots_a=len(points[sid,a["measurement_path"]]),
                        knots_b=len(points[sid,b["measurement_path"]]),matched_knots=0,comparable_knots=0,unmatched_a=None,unmatched_b=None,
                        median_separation_m=None,p95_separation_m=None,max_separation_m=None,max_abs_azimuth_delta_s=None,max_abs_slant_delta_s=None,status="knot_index_review")
                    rows=[]
                tables["grid_pairs"].append(pair);tables["grid_knots"].extend(rows)
        if orbit_path is None:continue
        link=source_orbits.get(sid);aid=link["asset_id"] if link else None
        orbit=orbits.get(aid) if link and link["status"]=="nominal_bracketed" else None
        for m in ms:range_doppler_rows(tables,s,m,points[sid,m["measurement_path"]],aid,sha.get(aid),orbit)
        # Reopen only verified annotation XMLs (no measurement raster decoding).
        try:
            with metadata.verified_zip(root,Product(sid,s["uuid"],0,0),supplemental=s["scope"]=="supplemental") as (_,receipt,_,_,read):
                require(receipt["archive_sha256"]==products[sid]["archive_sha256"],"Embedded source archive differs from metadata")
                for m in ms:
                    path=m["measurement_path"];vs=vectors[sid,path]
                    frames={}
                    try:frames=embedded_frames(read(m["annotation_path"]),m,vs)
                    except (ValueError,OSError,KeyError,zipfile.BadZipFile):pass
                    add_comparisons(tables,s,m,vs,frames,aid,sha.get(aid),orbit)
        except (ValueError,OSError,KeyError,zipfile.BadZipFile):
            # No plausible coordinate frame is inferred if archive verification fails.
            done={(r["scene_id"],r["measurement_path"]) for r in tables["measurement_comparison"]}
            for m in ms:
                if (sid,m["measurement_path"]) not in done:add_comparisons(tables,s,m,vectors[sid,m["measurement_path"]],{},aid,sha.get(aid),None)
    for aid,orbit in sorted(orbits.items()):tables["orbit_holdout"].extend(holdout(aid,sha[aid],orbit))
    grid=[r["max_separation_m"] for r in tables["grid_pairs"] if r["max_separation_m"] is not None]
    pos=[r["position_delta_m"] for r in tables["embedded_comparisons"] if r["position_delta_m"] is not None]
    residual=[r["position_residual_m"] for r in tables["orbit_holdout"]]
    summary=dict(source_products=len(roster),grid_pairs=len(tables["grid_pairs"]),grid_knots=len(tables["grid_knots"]),
        grid_pair_status=dict(Counter(r["status"] for r in tables["grid_pairs"])),max_grid_separation_m=maximum(grid),
        grid_pairs_over_50m=sum(x>50 for x in grid),embedded_vectors=len(tables["embedded_comparisons"]),
        embedded_vector_status=dict(Counter(r["status"] for r in tables["embedded_comparisons"])),compared_vectors=len(pos),
        max_position_delta_m=maximum(pos),p95_position_delta_m=percentile(pos,95),holdout_samples=len(residual),
        holdout_max_position_residual_m=maximum(residual),holdout_p95_position_residual_m=percentile(residual,95),
        range_doppler_knot_status=dict(Counter(r["status"] for r in tables["range_doppler_knots"])),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    path,_=snapshots.publish(root,FAMILY,SCHEMA,dict(inventory=parent,metadata=refs,precise_orbits=ref,policy=POLICY),
        SPECS,tables,summary,csv_tables=("grid_pairs","measurement_comparison","orbit_holdout","range_doppler_summary"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Geometry deterministic readback differs")
    return path,summary


def add_comparisons(tables,s,m,vs,frames,aid,sha,orbit):
    rows=[]
    for v in vs:
        frame=frames.get(v["xpath"])
        rows.append(dict(scene_id=s["scene_id"],scope=s["scope"],measurement_path=m["measurement_path"],polarization=m["polarization"],swath=m["swath"],
            annotation_sha256=m["annotation_sha256"],xpath=v["xpath"],time_utc=v["time_utc"],embedded_frame=frame,asset_id=aid,eof_sha256=sha,
            **compare_vector(v,frame,orbit)))
    tables["embedded_comparisons"].extend(rows)
    pos=[r["position_delta_m"] for r in rows if r["position_delta_m"] is not None]
    vel=[r["velocity_delta_m_s"] for r in rows if r["velocity_delta_m_s"] is not None]
    tables["measurement_comparison"].append(dict(scene_id=s["scene_id"],scope=s["scope"],measurement_path=m["measurement_path"],
        polarization=m["polarization"],swath=m["swath"],annotation_sha256=m["annotation_sha256"],asset_id=aid,
        embedded_vectors=len(vs),compared_vectors=len(pos),max_position_delta_m=maximum(pos),p95_position_delta_m=percentile(pos,95),
        max_velocity_delta_m_s=maximum(vel),status="all_vectors_compared" if len(pos)==len(vs) and pos else "partial_or_no_comparison_review"))
