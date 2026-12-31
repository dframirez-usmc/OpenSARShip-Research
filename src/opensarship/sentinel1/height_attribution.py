"""Fixed-annotation range/height closure and processor provenance diagnostics."""
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import math

import numpy as np

from .. import acquisition as acq
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, enrichment_discovery as discovery, enrichment_geometry as geo, geoid_context, metadata, range_doppler as rd, safe, snapshots, spatial_vtor as sv
from .planning import Product

FAMILY=("enhancements","sentinel1","height_attribution")
SCHEMA="opensarship-sentinel1-height-attribution-v1"
POLICY=("Fixed annotation lat/lon; verified POEORB; near-side range-equivalent ellipsoid height and "
        "remaining zero-Doppler rate. Explicit EGM96 N at annotation coordinates, H=0 and reported "
        "above-sea-height + N hypotheses only. Processor provenance from verified SAFE manifest; "
        "no inferred terrain height, corrected coordinate, accuracy, registration or label.")
BASE="solution_id:s scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s asset_id:s eof_sha256:s"
FIELDS=("status:s annotation_latitude:f annotation_longitude:f zero_ellipsoid_offset_m:f reported_above_sea_height_m:f "
        "geoid_undulation_m:f zero_h_range_residual_m:f zero_h_range_rate_m_s:f implied_ellipsoid_height_m:f "
        "implied_height_range_closure_m:f implied_height_range_rate_m_s:f implied_minus_reported_height_m:f "
        "msl_hypothesis_range_residual_m:f msl_hypothesis_range_rate_m_s:f reported_plus_geoid_height_m:f "
        "reported_plus_geoid_range_residual_m:f reported_plus_geoid_range_rate_m_s:f implied_minus_reported_plus_geoid_m:f")
PAIR=("pair_id:s scene_id:s scope:s swath:s pol_a:s pol_b:s matched:i height_compared:i reported_height_compared:i "
      "median_abs_implied_height_delta_m:f max_abs_implied_height_delta_m:f median_abs_reported_height_delta_m:f "
      "max_abs_reported_height_delta_m:f median_abs_implied_minus_reported_delta_m:f status:s")
SPECS={
    "processor_lineage":"scene_id:s scope:s uuid:s archive_sha256:s manifest_sha256:s processing_name:s processing_start:s software_name:s software_version:s software_xpath:s status:s",
    "knot_height_evidence":BASE+" xpath:s line:i pixel:i azimuth_time_utc:s slant_range_time_s:f "+FIELDS,
    "center_height_evidence":BASE+" raster_id:s observation_id:s azimuth_time_utc:s slant_range_time_s:f original_band_separation_m:f "+FIELDS,
    "measurement_height_summary":"scene_id:s scope:s product_type:s swath:s polarization:s measurement_path:s annotation_sha256:s software_version:s knots:i implied_heights:i geoid_hypotheses:i median_implied_height_m:f p95_abs_implied_height_m:f median_reported_height_m:f median_abs_implied_minus_reported_m:f median_abs_implied_minus_reported_plus_geoid_m:f p95_abs_implied_height_range_rate_m_s:f max_abs_implied_height_range_rate_m_s:f",
    "grid_height_pairs":PAIR,
    "center_height_pairs":PAIR+" raster_id:s observation_id:s original_band_separation_m:f",
    "processor_strata":"software_version:s product_type:s scope:s swath:s polarization:s measurements:i scenes:i knots:i implied_heights:i median_of_measurement_median_implied_height_m:f median_of_measurement_median_abs_implied_minus_reported_m:f median_of_measurement_median_abs_implied_minus_reported_plus_geoid_m:f",
}
NAMES=[f.split(":")[0] for f in FIELDS.split()]


def residual(s,v,p,n,h,radius):
    d=s-(p+h*n);distance=float(np.linalg.norm(d))
    require(distance>0,"Degenerate range vector")
    return float(distance-radius),float(np.dot(d,v)/distance)


def fixed_height(s,v,tau,lat,lon,reported=None,geoid=None):
    """Near intersection of geodetic normal line with range sphere, not terrain."""
    p=geo.ecef(lat,lon,0.)
    phi,lam=map(math.radians,(lat,lon))
    n=np.array([math.cos(phi)*math.cos(lam),math.cos(phi)*math.sin(lam),math.sin(phi)])
    s=np.asarray(s,dtype=float);v=np.asarray(v,dtype=float)
    require(s.shape==v.shape==(3,) and np.isfinite(s).all() and np.isfinite(v).all() and math.isfinite(tau) and tau>0,"Invalid range state")
    radius=geo.C*tau/2;d=s-p
    a=float(np.dot(d,n));b=float(np.dot(d,d)-radius*radius);disc=a*a-b
    zero,rate=residual(s,v,p,n,0.,radius)
    out={k:None for k in NAMES[5:]}
    out.update(status="range_height_root_review",zero_h_range_residual_m=zero,zero_h_range_rate_m_s=rate,geoid_undulation_m=geoid)
    # The near, visible root is stable even when b is small; the far root
    # is not an Earth-surface hypothesis. Preserve nulls on unsupported roots.
    if a>0 and disc>0:
        h=b/(a+math.sqrt(disc))
        if abs(h)<=10000:
            closure,rr=residual(s,v,p,n,h,radius)
            if abs(closure)<=rd.RANGE_CLOSURE_M and a-h>0:
                out.update(status="range_equivalent_height_diagnostic",implied_ellipsoid_height_m=h,
                    implied_height_range_closure_m=closure,implied_height_range_rate_m_s=rr)
                if reported is not None:out["implied_minus_reported_height_m"]=h-reported
    if geoid is not None:
        require(math.isfinite(geoid) and abs(geoid)<200,"Invalid geoid undulation")
        r,rr=residual(s,v,p,n,geoid,radius)
        out.update(msl_hypothesis_range_residual_m=r,msl_hypothesis_range_rate_m_s=rr)
        if reported is not None:
            h=reported+geoid;r,rr=residual(s,v,p,n,h,radius)
            out.update(reported_plus_geoid_height_m=h,reported_plus_geoid_range_residual_m=r,reported_plus_geoid_range_rate_m_s=rr)
            if out["implied_ellipsoid_height_m"] is not None:out["implied_minus_reported_plus_geoid_m"]=out["implied_ellipsoid_height_m"]-h
    return out


def extract_processing(raw):
    xml=safe.parse_manifest_xml(raw)
    # Only software under the designated processing metadataObject; not
    # arbitrary software or version-like strings elsewhere in the manifest.
    objs=[n for n in xml.iter() if safe.localname(n)=="metadataObject" and n.get("ID")=="processing"]
    candidates=[]
    if len(objs)==1:
        def walk(node,path,processor=None):
            if safe.localname(node)=="processing":processor=node
            if (safe.localname(node)=="software" and processor is not None
                    and "IPF" in (node.get("name") or "").upper() and node.get("version")):
                candidates.append((processor,node,path))
            counts=Counter()
            for child in node:
                n=safe.localname(child);counts[n]+=1
                walk(child,f"{path}/{n}[{counts[n]}]",processor)
        walk(objs[0],"/XFDU/metadataSection/metadataObject[@ID='processing']")
    if len(candidates)!=1:
        return dict(processing_name=None,processing_start=None,software_name=None,software_version=None,software_xpath=None,
                    status="processing_ambiguous" if len(candidates)>1 or len(objs)>1 else "processing_unavailable")
    p,sw,xpath=candidates[0]
    return dict(processing_name=p.get("name"),processing_start=p.get("start"),software_name=sw.get("name"),
                software_version=sw.get("version"),software_xpath=xpath,status="verified_ipf_manifest")


def processing_lineage(root,s,p):
    with metadata.verified_zip(root,Product(s["scene_id"],s["uuid"],0,0),supplemental=s["scope"]=="supplemental") as (_,receipt,inventory,indexed,read):
        require(receipt["archive_sha256"]==p["archive_sha256"] and inventory["inventory_sha256"]==p["inventory_sha256"],"SAFE processing source differs from metadata")
        raw=read("manifest.safe")
        sha=hashlib.sha256(raw).hexdigest()
        require(sha==indexed["manifest.safe"]["hashes"]["sha256"],"SAFE manifest hash differs")
        return dict(scene_id=s["scene_id"],scope=s["scope"],uuid=s["uuid"],archive_sha256=p["archive_sha256"],manifest_sha256=sha,**extract_processing(raw))


def evidence(row,orbit,grid,*,center=False):
    lat,lon=row["annotation_latitude"],row["annotation_longitude"]
    report=None if center else row["above_sea_height_m"]
    time=row["recomputed_azimuth_time_utc"] if center else row["azimuth_time_utc"]
    base={k.split(":")[0]:row[k.split(":")[0]] for k in BASE.split()}
    base.update(annotation_latitude=lat,annotation_longitude=lon,zero_ellipsoid_offset_m=row["annotation_offset_m"],reported_above_sea_height_m=report,
                azimuth_time_utc=time,slant_range_time_s=row["slant_range_time_s"])
    result={k:None for k in NAMES if k not in base}
    result["status"]="source_solution_review"
    if rd.solved(row) and orbit is not None and time and lat is not None and lon is not None:
        state=orbit.evaluate(geo.inv.utc(time))
        if state is not None:
            result.update(fixed_height(*state,row["slant_range_time_s"],lat,lon,report,grid.sample(lat,lon) if grid else None))
    base.update(result)
    if center:base.update(raster_id=row["raster_id"],observation_id=row["observation_id"],original_band_separation_m=row["original_band_separation_m"])
    else:base.update(xpath=row["xpath"],line=row["line"],pixel=row["pixel"])
    return base


def values(rows,k,absolute=False):
    return [abs(r[k]) if absolute else r[k] for r in rows if r[k] is not None]


def stats(s,m,rows,version):
    return dict(scene_id=s["scene_id"],scope=s["scope"],product_type=s["product_type"],swath=m["swath"],polarization=m["polarization"],
        measurement_path=m["measurement_path"],annotation_sha256=m["annotation_sha256"],software_version=version,knots=len(rows),
        implied_heights=len(values(rows,"implied_ellipsoid_height_m")),geoid_hypotheses=len(values(rows,"geoid_undulation_m")),
        median_implied_height_m=geo.percentile(values(rows,"implied_ellipsoid_height_m"),50),
        p95_abs_implied_height_m=geo.percentile(values(rows,"implied_ellipsoid_height_m",True),95),
        median_reported_height_m=geo.percentile(values(rows,"reported_above_sea_height_m"),50),
        median_abs_implied_minus_reported_m=geo.percentile(values(rows,"implied_minus_reported_height_m",True),50),
        median_abs_implied_minus_reported_plus_geoid_m=geo.percentile(values(rows,"implied_minus_reported_plus_geoid_m",True),50),
        p95_abs_implied_height_range_rate_m_s=geo.percentile(values(rows,"implied_height_range_rate_m_s",True),95),
        max_abs_implied_height_range_rate_m_s=geo.maximum(values(rows,"implied_height_range_rate_m_s",True)))


def pair(row,a,b,*,center=False):
    key=(lambda x:x["raster_id"]) if center else (lambda x:(x["line"],x["pixel"]))
    ai={key(r):r for r in a};bi={key(r):r for r in b}
    require(len(ai)==len(a) and len(bi)==len(b),"Duplicate pair height evidence")
    matched=sorted(ai.keys()&bi.keys())
    require(len(matched)==row["matched"],"Height pair matches differ from inversion")
    def delta(field):
        return [abs(ai[k][field]-bi[k][field]) for k in matched if ai[k][field] is not None and bi[k][field] is not None]
    implied,reported,relative=map(delta,("implied_ellipsoid_height_m","reported_above_sea_height_m","implied_minus_reported_height_m"))
    out={k:row[k] for k in ("pair_id","scene_id","scope","swath","pol_a","pol_b","matched")}
    out.update(height_compared=len(implied),reported_height_compared=len(reported),median_abs_implied_height_delta_m=geo.percentile(implied,50),
               max_abs_implied_height_delta_m=geo.maximum(implied),median_abs_reported_height_delta_m=geo.percentile(reported,50),
               max_abs_reported_height_delta_m=geo.maximum(reported),median_abs_implied_minus_reported_delta_m=geo.percentile(relative,50),
               status="paired_height_diagnostic" if implied else "pair_height_review")
    if center:out.update(raster_id=row["raster_id"],observation_id=row["observation_id"],original_band_separation_m=row["original_band_separation_m"])
    return out


def strata(rows):
    grouped=defaultdict(list)
    keys=("software_version","product_type","scope","swath","polarization")
    for r in rows:grouped[tuple(r[k] for k in keys)].append(r)
    result=[]
    for k,rs in sorted(grouped.items(),key=lambda x:repr(x[0])):
        out=dict(zip(keys,k));out.update(measurements=len(rs),scenes=len({r["scene_id"] for r in rs}),
            knots=sum(r["knots"] for r in rs),implied_heights=sum(r["implied_heights"] for r in rs))
        for field in ("median_implied_height_m","median_abs_implied_minus_reported_m","median_abs_implied_minus_reported_plus_geoid_m"):
            # These are medians of measurement medians, not a pooled knot statistic.
            out["median_of_measurement_"+field]=geo.percentile(values(rs,field),50)
        result.append(out)
    return result


@counted_operation
def run(root,inversion,*,geoid_path=None):
    root=acq.filesystem_root(Path(root))
    path=geo.ov.owned(root,inversion,rd.FAMILY,direct=True)
    manifest=bulk._plain_manifest(path,rd.SCHEMA);parents=manifest["identity"]["parents"]
    require(parents["policy"]==rd.POLICY,"Range-Doppler parent policy differs")
    p,im,roster,_,_=discovery.open_inventory(root,parents["inventory"]["path"])
    require(geo.ov.ref(root,p)==parents["inventory"],"Inventory lineage differs")
    refs,products,meas,_,_=geo.metadata_inputs(root,im,roster)
    require(refs==parents["metadata"],"Range-Doppler metadata lineage differs")
    orbit_ref,orbits,hashes,links=geo.open_orbits(root,parents["precise_orbits"]["path"],parents["inventory"])
    require(orbit_ref==parents["precise_orbits"] and set(links)=={s["scene_id"] for s in roster},"Orbit lineage differs")
    gridref=None;grid=None
    if geoid_path is not None:gridref,grid=geoid_context.verify(root,geoid_path)
    knots=defaultdict(list);centers=defaultdict(list)
    for rel,target in (("knot_solutions",knots),("center_solutions",centers)):
        rows=sv.rows(path,rel)
        require(len(rows)==manifest["counts"][rel] and digest(rows)==manifest["identity"]["relations"][rel],"Inversion relation differs")
        require(len({r["solution_id"] for r in rows})==len(rows),"Duplicate inversion solution")
        for r in rows:target[r["scene_id"],r["measurement_path"]].append(r)
    tables={k:[] for k in SPECS};kb={};cb={}
    for s in progress(roster,total=len(roster),desc="Height attribution",quiet=True):
        sid=s["scene_id"];lineage=processing_lineage(root,s,products[sid]);tables["processor_lineage"].append(lineage)
        link=links[sid];aid=link["asset_id"];orbit=orbits.get(aid) if link["status"]=="nominal_bracketed" else None
        for m in sorted(meas[sid],key=lambda r:r["measurement_path"]):
            key=sid,m["measurement_path"]
            for source,rel,is_center,by in ((knots,"knot_height_evidence",False,kb),(centers,"center_height_evidence",True,cb)):
                rs=source[key]
                require(all(r["annotation_sha256"]==m["annotation_sha256"] and r["asset_id"]==aid and r["eof_sha256"]==hashes.get(aid) for r in rs),
                        "Inversion measurement/orbit provenance differs")
                out=[evidence(r,orbit,grid,center=is_center) for r in rs];tables[rel].extend(out);by[key]=out
                if not is_center:tables["measurement_height_summary"].append(stats(s,m,out,lineage["software_version"]))
    require(len(tables["knot_height_evidence"])==manifest["counts"]["knot_solutions"] and len(tables["center_height_evidence"])==manifest["counts"]["center_solutions"],"Height evidence coverage differs")
    for old,new,by,is_center in (("grid_inversion_pairs","grid_height_pairs",kb,False),("center_inversion_pairs","center_height_pairs",cb,True)):
        rows=sv.rows(path,old)
        require(digest(rows)==manifest["identity"]["relations"][old],"Pair relation differs")
        for r in rows:
            a=by[r["scene_id"],r["measurement_a"]];b=by[r["scene_id"],r["measurement_b"]]
            if is_center:a=[x for x in a if x["raster_id"]==r["raster_id"]];b=[x for x in b if x["raster_id"]==r["raster_id"]]
            tables[new].append(pair(r,a,b,center=is_center))
    tables["processor_strata"]=strata(tables["measurement_height_summary"])
    ks=tables["knot_height_evidence"];cs=tables["center_height_evidence"]
    summary=dict(source_products=len(roster),processor_status=dict(Counter(r["status"] for r in tables["processor_lineage"])),
        processor_versions=dict(Counter(r["software_version"] or "unavailable" for r in tables["processor_lineage"])),
        knots=len(ks),knot_status=dict(Counter(r["status"] for r in ks)),centers=len(cs),center_status=dict(Counter(r["status"] for r in cs)),
        geoid_hypothesis_knots=len(values(ks,"geoid_undulation_m")),geoid_hypothesis_centers=len(values(cs,"geoid_undulation_m")),
        median_abs_implied_minus_reported_m=geo.percentile(values(ks,"implied_minus_reported_height_m",True),50),
        median_abs_implied_minus_reported_plus_geoid_m=geo.percentile(values(ks,"implied_minus_reported_plus_geoid_m",True),50),
        p95_abs_implied_height_range_rate_m_s=geo.percentile(values(ks,"implied_height_range_rate_m_s",True),95),
        grid_pairs=len(tables["grid_height_pairs"]),center_pairs=len(tables["center_height_pairs"]),processor_strata=len(tables["processor_strata"]),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    dest,_=snapshots.publish(root,FAMILY,SCHEMA,dict(range_doppler=geo.ov.ref(root,path),geoid=gridref,policy=POLICY),SPECS,tables,summary,
        csv_tables=("processor_lineage","measurement_height_summary","grid_height_pairs","center_height_evidence","center_height_pairs","processor_strata"))
    require(all(sv.rows(dest,n)==rows for n,rows in tables.items()) and read_json(dest/"summary.json")==summary,"Height attribution readback differs")
    return dest,summary
