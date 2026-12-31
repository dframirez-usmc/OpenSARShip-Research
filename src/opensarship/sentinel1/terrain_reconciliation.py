"""Read-only SAFE terrain-function and reported-height reconstruction evidence."""
from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import hashlib

from .. import acquisition as acq
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, enrichment_discovery as discovery, enrichment_geometry as geo, height_attribution as ha, metadata, range_doppler as rd, safe, snapshots, spatial_vtor as sv
from .planning import Product

FAMILY=("enhancements","sentinel1","terrain_reconciliation")
SCHEMA="opensarship-sentinel1-terrain-reconciliation-v1"
POLICY=("Verify exact parent artifacts and retained SAFE members; preserve outer and nested processing software separately; "
        "linear in-support terrainHeightList interpolation, singleton only explicit constant hypothesis; "
        "reported numeric height and terrain height as ellipsoid hypotheses independently inverted at verified timing. "
        "No true terrain, coordinate correction, registration acceptance or label promotion.")
MEAS="scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s"
PROD="scene_id:s scope:s uuid:s archive_sha256:s manifest_sha256:s"
SAMPLE=("terrain_status:s terrain_numeric_height_m:f terrain_left_utc:s terrain_right_utc:s "
        "terrain_minus_reported_m:f terrain_minus_implied_m:f")
SOL=("reported_reconstruction_status:s reported_solution_latitude:f reported_solution_longitude:f reported_annotation_offset_m:f "
     "terrain_reconstruction_status:s terrain_solution_latitude:f terrain_solution_longitude:f terrain_annotation_offset_m:f")
SPECS={
    "processor_selection":PROD+" processing_name:s processing_start:s software_name:s software_version:s software_xpath:s outer_ipf_candidates:i nested_ipf_candidates:i status:s",
    "processor_candidates":PROD+" candidate_id:s processing_xpath:s processing_depth:i processing_name:s processing_start:s processing_stop:s facility_name:s software_name:s software_version:s software_xpath:s role:s",
    "terrain_profile_samples":MEAS+" sample_id:s xpath:s ordinal:i azimuth_time_utc:s raw_azimuth_time:s raw_value:s height_m:f status:s",
    "terrain_profile_summary":MEAS+" software_version:s declared_count:i samples:i valid_samples:i first_utc:s last_utc:s min_height_m:f max_height_m:f status:s",
    "knot_reconstruction":MEAS+" solution_id:s line:i pixel:i azimuth_time_utc:s slant_range_time_s:f annotation_latitude:f annotation_longitude:f original_zero_offset_m:f reported_numeric_height_m:f implied_ellipsoid_height_m:f "+SAMPLE+" "+SOL,
    "center_reconstruction":MEAS+" solution_id:s raster_id:s observation_id:s azimuth_time_utc:s slant_range_time_s:f annotation_latitude:f annotation_longitude:f original_zero_offset_m:f original_band_separation_m:f reported_numeric_height_m:f implied_ellipsoid_height_m:f "+SAMPLE+" "+SOL,
    "measurement_reconstruction_summary":MEAS+" software_version:s product_type:s knots:i reported_reconstructed:i terrain_reconstructed:i terrain_interpolated:i terrain_singleton_hypothesis:i median_original_zero_offset_m:f median_reported_annotation_offset_m:f p95_reported_annotation_offset_m:f max_reported_annotation_offset_m:f median_abs_terrain_minus_reported_m:f max_abs_terrain_minus_reported_m:f median_terrain_annotation_offset_m:f",
    "profile_pairs":"scene_id:s scope:s measurement_a:s measurement_b:s annotation_sha_a:s annotation_sha_b:s swath_a:s swath_b:s pol_a:s pol_b:s relation:s comparable_times:i singleton_hypothesis_times:i median_abs_terrain_difference_m:f max_abs_terrain_difference_m:f status:s",
    "grid_reconstruction_pairs":"pair_id:s scene_id:s scope:s swath:s pol_a:s pol_b:s software_version:s matched:i original_max_annotation_separation_m:f reported_height_comparable:i max_reported_height_reconstruction_separation_m:f max_abs_original_vs_reported_separation_m:f terrain_height_comparable:i max_terrain_height_reconstruction_separation_m:f median_abs_terrain_height_difference_m:f max_abs_terrain_height_difference_m:f status:s",
    "center_reconstruction_pairs":"pair_id:s scene_id:s scope:s swath:s pol_a:s pol_b:s software_version:s matched:i original_max_annotation_separation_m:f reported_height_comparable:i max_reported_height_reconstruction_separation_m:f max_abs_original_vs_reported_separation_m:f terrain_height_comparable:i max_terrain_height_reconstruction_separation_m:f median_abs_terrain_height_difference_m:f max_abs_terrain_height_difference_m:f status:s raster_id:s observation_id:s",
}


def base(row,spec):
    return {k.split(":")[0]:row[k.split(":")[0]] for k in spec.split()}


def processors(raw,product):
    """Use only direct software under outer processing/facility for nomination."""
    xml=safe.parse_manifest_xml(raw)
    objects=[n for n in xml.iter() if safe.localname(n)=="metadataObject" and n.get("ID")=="processing"]
    rows=[];outer=[]
    def walk(node,path,stack=(),facility=None,parent=None):
        name=safe.localname(node)
        if name=="processing":
            stack=(*stack,(node,path));facility=None
        if name=="facility":facility=node
        if name=="software" and stack:
            p,pp=stack[-1];is_ipf="IPF" in (node.get("name") or "").upper() and bool(node.get("version"))
            direct=(parent is not None and safe.localname(parent)=="facility" and parent in list(p))
            role=("outer_ipf" if len(stack)==1 and direct else "nested_or_indirect_ipf") if is_ipf else "other_software"
            rows.append(dict(product,candidate_id=digest([product["scene_id"],path]),processing_xpath=pp,
                processing_depth=len(stack)-1,processing_name=p.get("name"),processing_start=p.get("start"),
                processing_stop=p.get("stop"),facility_name=facility.get("name") if facility is not None else None,
                software_name=node.get("name"),software_version=node.get("version"),software_xpath=path,role=role))
        if name=="processing" and len(stack)==1:outer.append(path)
        counts=Counter()
        for child in node:
            n=safe.localname(child);counts[n]+=1
            walk(child,f"{path}/{n}[{counts[n]}]",stack,facility,node)
    for i,obj in enumerate(objects,1):
        walk(obj,f"/XFDU/metadataSection/metadataObject[@ID='processing'][{i}]")
    eligible=[r for r in rows if r["role"]=="outer_ipf"]
    selection=dict(product,processing_name=None,processing_start=None,software_name=None,software_version=None,software_xpath=None,
        outer_ipf_candidates=len(eligible),nested_ipf_candidates=sum(r["role"]=="nested_or_indirect_ipf" for r in rows),
        status="outer_ipf_ambiguous" if len(objects)>1 or len(outer)>1 or len(eligible)>1 else "outer_ipf_unavailable")
    if len(objects)==len(outer)==len(eligible)==1:
        selection.update({k:eligible[0][k] for k in ("processing_name","processing_start","software_name","software_version","software_xpath")},status="verified_outer_ipf_manifest")
    return selection,rows


def profile(raw,measurement):
    xml=metadata.parse_xml(raw)
    lists=metadata.locate(xml,"generalAnnotation/terrainHeightList")
    out=[];declared=None
    status="terrain_list_missing" if not lists else "terrain_list_ambiguous"
    if len(lists)==1:
        node=lists[0]
        declared=metadata.normalized(node.get("count"),"int")
        entries=metadata.children(node,"terrainHeight")
        for i,item in enumerate(entries,1):
            t=metadata.value(item,"azimuthTime","time");h=metadata.value(item,"value","float")
            path=f"/{safe.localname(xml)}/generalAnnotation/terrainHeightList/terrainHeight[{i}]"
            out.append(dict(measurement,sample_id=digest([measurement["scene_id"],measurement["measurement_path"],measurement["annotation_sha256"],path]),
                xpath=path,ordinal=i,azimuth_time_utc=t,raw_azimuth_time=metadata.value(item,"azimuthTime","text"),
                raw_value=metadata.value(item,"value","text"),height_m=h,
                status="present" if t is not None and h is not None and abs(h)<=10000 else "terrain_sample_review"))
        good=all(r["status"]=="present" for r in out)
        times=[geo.inv.utc(r["azimuth_time_utc"]) for r in out] if good else []
        status=("terrain_profile_valid" if declared==len(out) and out and good and all(a<b for a,b in zip(times,times[1:]))
                else "terrain_profile_review")
    valid=[r for r in out if r["status"]=="present"]
    return dict(measurement,declared_count=declared,samples=len(out),valid_samples=len(valid),
        first_utc=valid[0]["azimuth_time_utc"] if valid else None,last_utc=valid[-1]["azimuth_time_utc"] if valid else None,
        min_height_m=min((r["height_m"] for r in valid),default=None),max_height_m=max((r["height_m"] for r in valid),default=None),status=status),out


class Profile:
    def __init__(self,summary,rows,source_times):
        self.valid=summary["status"]=="terrain_profile_valid"
        self.times=[geo.inv.utc(r["azimuth_time_utc"]) for r in rows] if self.valid else []
        self.heights=[r["height_m"] for r in rows] if self.valid else []
        source=sorted(geo.inv.utc(t) for t in source_times if t)
        self.support=(source[0],source[-1]) if source else None

    def sample(self,time):
        empty=(None,None,None)
        if not self.valid or not time:return "terrain_profile_unavailable",*empty
        t=geo.inv.utc(time)
        i=bisect_left(self.times,t)
        if i<len(self.times) and self.times[i]==t:return "exact_terrain_sample",self.heights[i],t.isoformat(),t.isoformat()
        if len(self.times)==1:
            # A constant hypothesis is explicitly not an observed interpolation.
            if self.support and self.support[0]<=t<=self.support[1]:
                return "singleton_constant_hypothesis",self.heights[0],self.times[0].isoformat(),self.times[0].isoformat()
        elif 0<i<len(self.times):
            a,b=self.times[i-1:i+1];f=(t-a).total_seconds()/(b-a).total_seconds()
            return "linear_terrain_interpolation",self.heights[i-1]+f*(self.heights[i]-self.heights[i-1]),a.isoformat(),b.isoformat()
        return "terrain_time_outside_support",*empty


def recon(row,old,prof,orbit,cache,*,center=False):
    time=old["azimuth_time_utc"];tau=old["slant_range_time_s"]
    h=old["reported_above_sea_height_m"]
    status,terrain,left,right=prof.sample(time)
    implied=old["implied_ellipsoid_height_m"]
    out=dict(base(old,MEAS),solution_id=old["solution_id"],azimuth_time_utc=time,slant_range_time_s=tau,
        annotation_latitude=old["annotation_latitude"],annotation_longitude=old["annotation_longitude"],original_zero_offset_m=old["zero_ellipsoid_offset_m"],
        reported_numeric_height_m=h,implied_ellipsoid_height_m=implied,terrain_status=status,terrain_numeric_height_m=terrain,
        terrain_left_utc=left,terrain_right_utc=right,
        terrain_minus_reported_m=terrain-h if terrain is not None and h is not None else None,
        terrain_minus_implied_m=terrain-implied if terrain is not None and implied is not None else None)
    if center:out.update(raster_id=old["raster_id"],observation_id=old["observation_id"],original_band_separation_m=old["original_band_separation_m"])
    else:out.update(line=old["line"],pixel=old["pixel"])
    for name,height in (("reported",h),("terrain",terrain)):
        solution=None
        outcome="height_unavailable"
        if height is not None and rd.solved(row) and orbit is not None and time and tau is not None:
            key=(time,tau,height)
            if key not in cache:
                state=orbit.evaluate(geo.inv.utc(time))
                try:cache[key]=rd.solve(*state,tau,height) if state is not None and abs(height)<=10000 else None
                except (ValueError,TypeError,OverflowError):cache[key]=None
            solution=cache[key];outcome="height_hypothesis_solution_diagnostic" if solution else "height_hypothesis_review"
        coords=rd.coords(solution) if solution else (None,None)
        out.update({name+"_reconstruction_status":outcome,name+"_solution_latitude":coords[0],name+"_solution_longitude":coords[1],
                    name+"_annotation_offset_m":rd.annotation_distance(coords,(old["annotation_latitude"],old["annotation_longitude"]))})
    return out


def meas_summary(m,rows,version,product_type):
    def v(k,abs_=False):return ha.values(rows,k,abs_)
    return dict(m,software_version=version,product_type=product_type,knots=len(rows),
        reported_reconstructed=len(v("reported_annotation_offset_m")),terrain_reconstructed=len(v("terrain_annotation_offset_m")),
        terrain_interpolated=sum(r["terrain_status"]=="linear_terrain_interpolation" for r in rows),
        terrain_singleton_hypothesis=sum(r["terrain_status"]=="singleton_constant_hypothesis" for r in rows),
        median_original_zero_offset_m=geo.percentile(v("original_zero_offset_m"),50),
        median_reported_annotation_offset_m=geo.percentile(v("reported_annotation_offset_m"),50),
        p95_reported_annotation_offset_m=geo.percentile(v("reported_annotation_offset_m"),95),
        max_reported_annotation_offset_m=geo.maximum(v("reported_annotation_offset_m")),
        median_abs_terrain_minus_reported_m=geo.percentile(v("terrain_minus_reported_m",True),50),
        max_abs_terrain_minus_reported_m=geo.maximum(v("terrain_minus_reported_m",True)),
        median_terrain_annotation_offset_m=geo.percentile(v("terrain_annotation_offset_m"),50))


def profile_pair(a,pa,b,pb):
    # Union of actual record times; no multi-sample extrapolation. Preserve
    # whether any comparison used a singleton constant hypothesis.
    ds=[];single=0
    for t in sorted(set(pa.times+pb.times)):
        sa,ha_,_,_=pa.sample(t.isoformat());sb,hb,_,_=pb.sample(t.isoformat())
        if ha_ is not None and hb is not None:
            ds.append(abs(ha_-hb));single+=("singleton_constant_hypothesis" in (sa,sb))
    relation="same_swath_cross_pol" if a["swath"]==b["swath"] else "cross_swath_same_pol" if a["polarization"]==b["polarization"] else "cross_swath_cross_pol"
    return dict(scene_id=a["scene_id"],scope=a["scope"],measurement_a=a["measurement_path"],measurement_b=b["measurement_path"],
        annotation_sha_a=a["annotation_sha256"],annotation_sha_b=b["annotation_sha256"],swath_a=a["swath"],swath_b=b["swath"],
        pol_a=a["polarization"],pol_b=b["polarization"],relation=relation,comparable_times=len(ds),singleton_hypothesis_times=single,
        median_abs_terrain_difference_m=geo.percentile(ds,50),max_abs_terrain_difference_m=geo.maximum(ds),status="terrain_profile_comparison_diagnostic" if ds else "terrain_profile_comparison_unavailable")


def pair(row,a,b,*,center=False):
    key=(lambda x:x["raster_id"]) if center else (lambda x:(x["line"],x["pixel"]))
    ai={key(r):r for r in a};bi={key(r):r for r in b}
    require(len(ai)==len(a) and len(bi)==len(b),"Duplicate reconstruction pair key")
    matched=sorted(ai.keys()&bi.keys())
    require(len(matched)==row["matched"],"Reconstruction pair matches differ")
    orig=[];reported=[];errors=[];terrain=[];dh=[]
    for k in matched:
        x,y=ai[k],bi[k]
        d=rd.annotation_distance((x["annotation_latitude"],x["annotation_longitude"]),(y["annotation_latitude"],y["annotation_longitude"]))
        if d is not None:orig.append(d)
        for name,target in (("reported",reported),("terrain",terrain)):
            dist=rd.annotation_distance((x[name+"_solution_latitude"],x[name+"_solution_longitude"]),(y[name+"_solution_latitude"],y[name+"_solution_longitude"]))
            if dist is not None:
                target.append(dist)
                if name=="reported" and d is not None:errors.append(abs(dist-d))
        if x["terrain_numeric_height_m"] is not None and y["terrain_numeric_height_m"] is not None:dh.append(abs(x["terrain_numeric_height_m"]-y["terrain_numeric_height_m"]))
    out={k:row[k] for k in ("pair_id","scene_id","scope","swath","pol_a","pol_b","matched")}
    out.update(original_max_annotation_separation_m=geo.maximum(orig),reported_height_comparable=len(reported),
        max_reported_height_reconstruction_separation_m=geo.maximum(reported),max_abs_original_vs_reported_separation_m=geo.maximum(errors),
        terrain_height_comparable=len(terrain),max_terrain_height_reconstruction_separation_m=geo.maximum(terrain),
        median_abs_terrain_height_difference_m=geo.percentile(dh,50),max_abs_terrain_height_difference_m=geo.maximum(dh),
        status="reconstruction_pair_diagnostic" if reported or terrain else "reconstruction_pair_unavailable")
    if center:out.update(raster_id=row["raster_id"],observation_id=row["observation_id"])
    return out


def relation(path,manifest,name):
    rows=sv.rows(path,name)
    require(len(rows)==manifest["counts"][name] and digest(rows)==manifest["identity"]["relations"][name],"Parent relation differs: "+name)
    return rows


@counted_operation
def run(root,height_path):
    root=acq.filesystem_root(Path(root))
    hp=geo.ov.owned(root,height_path,ha.FAMILY,direct=True);hm=bulk._plain_manifest(hp,ha.SCHEMA);hpar=hm["identity"]["parents"]
    require(hpar["policy"]==ha.POLICY,"Height attribution policy differs")
    path=geo.ov.owned(root,hpar["range_doppler"]["path"],rd.FAMILY,direct=True);manifest=bulk._plain_manifest(path,rd.SCHEMA);parents=manifest["identity"]["parents"]
    require(geo.ov.ref(root,path)==hpar["range_doppler"] and parents["policy"]==rd.POLICY,"Inversion lineage differs")
    p,im,roster,_,_=discovery.open_inventory(root,parents["inventory"]["path"])
    require(geo.ov.ref(root,p)==parents["inventory"],"Inventory lineage differs")
    refs,products,meas,_,_=geo.metadata_inputs(root,im,roster);require(refs==parents["metadata"],"Metadata lineage differs")
    orbit_ref,orbits,hashes,links=geo.open_orbits(root,parents["precise_orbits"]["path"],parents["inventory"])
    require(orbit_ref==parents["precise_orbits"] and set(links)=={s["scene_id"] for s in roster},"Orbit lineage differs")
    groups=[]
    for rrel,hrel in (("knot_solutions","knot_height_evidence"),("center_solutions","center_height_evidence")):
        rr=relation(path,manifest,rrel);hh=relation(hp,hm,hrel)
        by=defaultdict(list);hi={r["solution_id"]:r for r in hh}
        require(len(rr)==len(hi)==len(hh) and len({r["solution_id"] for r in rr})==len(rr),"Height row coverage differs")
        for r in rr:
            h=hi[r["solution_id"]]
            require(base(r,MEAS)==base(h,MEAS) and all(r[k]==h[k] for k in ("asset_id","eof_sha256","slant_range_time_s","annotation_latitude","annotation_longitude"))
                    and h["azimuth_time_utc"]==r.get("recomputed_azimuth_time_utc",r["azimuth_time_utc"])
                    and h["reported_above_sea_height_m"]==r.get("above_sea_height_m"),"Height evidence differs from inversion")
            by[r["scene_id"],r["measurement_path"]].append((r,h))
        groups.append(by)
    proc={r["scene_id"]:r for r in relation(hp,hm,"processor_lineage")};require(set(proc)==set(links),"Processor source coverage differs")
    tables={k:[] for k in SPECS};kb={};cb={}
    for s in progress(roster,total=len(roster),desc="Terrain reconciliation",quiet=True):
        sid=s["scene_id"];link=links[sid];aid=link["asset_id"];orbit=orbits.get(aid) if link["status"]=="nominal_bracketed" else None
        cache={};profiles=[]
        with metadata.verified_zip(root,Product(sid,s["uuid"],0,0),supplemental=s["scope"]=="supplemental") as (_,receipt,inv,indexed,read):
            require(receipt["archive_sha256"]==products[sid]["archive_sha256"] and inv["inventory_sha256"]==products[sid]["inventory_sha256"],"SAFE source differs")
            raw=read("manifest.safe");sha=hashlib.sha256(raw).hexdigest()
            require(sha==indexed["manifest.safe"]["hashes"]["sha256"]==proc[sid]["manifest_sha256"],"Processing manifest lineage differs")
            selection,candidates=processors(raw,dict(scene_id=sid,scope=s["scope"],uuid=s["uuid"],archive_sha256=receipt["archive_sha256"],manifest_sha256=sha))
            tables["processor_selection"].append(selection);tables["processor_candidates"].extend(candidates)
            for m in sorted(meas[sid],key=lambda v:v["measurement_path"]):
                mp=m["measurement_path"];key=sid,mp;mr=base(dict(m,scope=s["scope"]),MEAS)
                raw=read(m["annotation_path"]);require(hashlib.sha256(raw).hexdigest()==m["annotation_sha256"],"Terrain annotation hash differs")
                ps,pr=profile(raw,mr);ps["software_version"]=selection["software_version"]
                tables["terrain_profile_summary"].append(ps);tables["terrain_profile_samples"].extend(pr)
                source_times=[h["azimuth_time_utc"] for _,h in groups[0][key] if h["azimuth_time_utc"]]
                pf=Profile(ps,pr,source_times);profiles.append((mr,pf))
                for i,(by,rel) in enumerate(((kb,"knot_reconstruction"),(cb,"center_reconstruction"))):
                    source=groups[i][key]
                    require(all(r["annotation_sha256"]==m["annotation_sha256"] and r["asset_id"]==aid and r["eof_sha256"]==hashes.get(aid) for r,_ in source),"Reconstruction provenance differs")
                    out=[recon(r,h,pf,orbit,cache,center=bool(i)) for r,h in source]
                    tables[rel].extend(out);by[key]=out
                    if i==0:tables["measurement_reconstruction_summary"].append(meas_summary(mr,out,selection["software_version"],s["product_type"]))
        for (a,pa),(b,pb) in combinations(profiles,2):tables["profile_pairs"].append(profile_pair(a,pa,b,pb))
    require(len(tables["knot_reconstruction"])==manifest["counts"]["knot_solutions"] and len(tables["center_reconstruction"])==manifest["counts"]["center_solutions"],"Reconstruction source coverage differs")
    versions={r["scene_id"]:r["software_version"] for r in tables["processor_selection"]}
    for old,new,by,center in (("grid_inversion_pairs","grid_reconstruction_pairs",kb,False),("center_inversion_pairs","center_reconstruction_pairs",cb,True)):
        for row in relation(path,manifest,old):
            a=by[row["scene_id"],row["measurement_a"]];b=by[row["scene_id"],row["measurement_b"]]
            if center:a=[r for r in a if r["raster_id"]==row["raster_id"]];b=[r for r in b if r["raster_id"]==row["raster_id"]]
            tables[new].append(dict(pair(row,a,b,center=center),software_version=versions[row["scene_id"]]))
    ks=tables["knot_reconstruction"];cs=tables["center_reconstruction"];selections=tables["processor_selection"];ps=tables["terrain_profile_summary"]
    summary=dict(source_products=len(roster),processor_status=dict(Counter(r["status"] for r in selections)),
        processor_versions=dict(Counter(r["software_version"] or "unavailable" for r in selections)),processor_candidates=len(tables["processor_candidates"]),
        terrain_profile_status=dict(Counter(r["status"] for r in ps)),terrain_samples=len(tables["terrain_profile_samples"]),
        knots=len(ks),centers=len(cs),knot_terrain_status=dict(Counter(r["terrain_status"] for r in ks)),
        center_terrain_status=dict(Counter(r["terrain_status"] for r in cs)),reported_reconstructed_knots=len(ha.values(ks,"reported_annotation_offset_m")),
        median_reported_annotation_offset_m=geo.percentile(ha.values(ks,"reported_annotation_offset_m"),50),
        p95_reported_annotation_offset_m=geo.percentile(ha.values(ks,"reported_annotation_offset_m"),95),
        max_reported_annotation_offset_m=geo.maximum(ha.values(ks,"reported_annotation_offset_m")),
        median_abs_terrain_minus_reported_m=geo.percentile(ha.values(ks,"terrain_minus_reported_m",True),50),
        terrain_reconstructed_centers=len(ha.values(cs,"terrain_annotation_offset_m")),
        max_terrain_center_annotation_offset_m=geo.maximum(ha.values(cs,"terrain_annotation_offset_m")),
        grid_pairs=len(tables["grid_reconstruction_pairs"]),center_pairs=len(tables["center_reconstruction_pairs"]),profile_pairs=len(tables["profile_pairs"]),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    dest,_=snapshots.publish(root,FAMILY,SCHEMA,dict(height_attribution=geo.ov.ref(root,hp),policy=POLICY),SPECS,tables,summary,
        csv_tables=("processor_selection","processor_candidates","terrain_profile_summary","measurement_reconstruction_summary","profile_pairs","grid_reconstruction_pairs","center_reconstruction","center_reconstruction_pairs"))
    require(all(sv.rows(dest,n)==rows for n,rows in tables.items()) and read_json(dest/"summary.json")==summary,"Terrain reconciliation readback differs")
    return dest,summary
