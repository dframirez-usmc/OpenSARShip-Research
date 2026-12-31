"""Bounded historical environmental discovery; no vessel label inference.

Search OCN on actual sensing intervals and scene footprints, not acquisition
identity. Plan hourly fields from the immutable canonical SAR-center records.
No environmental values or provider availability are inferred from a plan.
"""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import math
from pathlib import Path

from .. import acquisition as acq, vtor_canonical
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, cdse, enrichment_discovery as discovery, enrichment_inventory as inv, siblings, slc_registration as slc, snapshots, spatial_vtor as sv

PLAN_FAMILY=("enhancements","sentinel1","environment_request_plan")
PLAN_SCHEMA="opensarship-sentinel1-environment-request-plan-v1"
OCN_FAMILY=("enhancements","sentinel1","nearby_ocn_inventory")
OCN_SCHEMA="opensarship-sentinel1-nearby-ocn-inventory-v1"
PLAN_POLICY="All canonical observations; unique reported SAR center only; within-scene SAR UTC else scene midpoint explicitly; hourly +/-4h, bracket +/-1h; bounded tile/day subsets, provenance only, no transfer or inferred observations."
OCN_POLICY="All Sentinel-1 platforms/modes/takes; <=1h and <=4h sensing-interval gap nested; positive source footprint intersection, no vessel identity or native cell support inference; metadata only."
PROVIDERS={
    "era5":dict(dataset="reanalysis-era5-single-levels",spacing=.25,variables=("10m_u_component_of_wind","10m_v_component_of_wind"),depth_m=None),
    "globcurrent":dict(dataset="cmems_obs-mob_glo_phy-cur_my_0.125deg_PT1H-i",spacing=.125,variables=("uo","vo"),depth_m=0.),
}
PLAN_SPECS={
    "observation_targets":"observation_id:s scene_id:s position_id:s latitude:f longitude:f sar_time_utc:s sample_time_utc:s time_basis:s status:s",
    "requests":"request_id:s provider:s dataset:s day:s start_utc:s stop_utc:s west:f south:f east:f north:f spacing_deg:f depth_m:f variables_json:s target_count:i estimated_field_bytes:i",
    "request_targets":"request_id:s observation_id:s provider:s",
}
OCN_SPECS={
    "queries":inv.SPECS["discovery_queries"],"assets":inv.SPECS["product_inventory"],
    "links":"link_id:s query_id:s scene_id:s asset_id:s gap_seconds:f midpoint_delta_seconds:f footprint_overlap:b same_take:b within_1h:b within_4h:b status:s",
    "coverage":"scene_id:s scope:s query_id:s complete:b candidates_1h:i candidates_4h:i status:s",
}


def open_parents(root,inventory):
    root=acq.filesystem_root(Path(root))
    p,m,roster,_,_=discovery.open_inventory(root,inventory)
    _,again,parents,graph,_,_=inv.open_inputs(root,m["identity"]["parents"]["review"]["path"])
    require(roster==again,"Environmental source roster differs")
    cr=graph.manifest["identity"]["parents"]["canonical"]
    cp=ov.owned(root,cr["path"],("enhancements","vtor","canonical",vtor_canonical.VERSION),direct=True)
    require(ov.ref(root,cp)==cr,"Environmental canonical fingerprint differs")
    cm=bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","position_evidence.parquet"])
    obs=sv.rows(cp,"observations");pos=sv.rows(cp,"position_evidence")
    require(len(obs)==cm["counts"]["observations"] and len(pos)==cm["counts"]["position_evidence"],"Canonical environment counts differ")
    return root,roster,obs,pos,dict(inventory=ov.ref(root,p),canonical=cr,review=parents["review"],spatial_vtor=graph.ref)


def target_rows(roster,obs,positions):
    source={r["scene_id"]:r for r in roster if r["scope"]=="canonical"}
    by=defaultdict(list)
    for p in positions:
        if p["kind"]=="sar_center":by[p["observation_id"]].append(p)
    require(len(obs)==len({r["observation_id"] for r in obs}),"Duplicate observation")
    out=[]
    for o in sorted(obs,key=lambda r:r["observation_id"]):
        s=source[o["scene_id"]];a,b=inv.utc(s["start_utc"]),inv.utc(s["stop_utc"])
        t=None
        try:t=inv.utc(o.get("sar_datetime_utc"))
        except (ValueError,TypeError,OverflowError):pass
        within=t is not None and a<=t<=b
        sample=t if within else a+(b-a)/2
        p=slc.reported_position(by[o["observation_id"]])
        out.append(dict(observation_id=o["observation_id"],scene_id=o["scene_id"],position_id=p["position_id"] if p else None,
            latitude=float(p["latitude"]) if p else None,longitude=float(p["longitude"]) if p else None,
            sar_time_utc=inv.iso(t) if t else None,sample_time_utc=inv.iso(sample),
            time_basis="reported_sar_within_sensing" if within else "catalogue_scene_midpoint",
            status="environment_request_candidate" if p else "no_unique_reported_sar_center"))
    return out


def hourly_bounds(t):
    lo=t-timedelta(hours=4);hi=t+timedelta(hours=4)
    lo=lo.replace(minute=0,second=0,microsecond=0)
    h=hi.replace(minute=0,second=0,microsecond=0)
    hi=h if h==hi else h+timedelta(hours=1)
    return lo,hi


def request_rows(targets):
    # Two-degree tiles avoid huge regional rectangles; each request covers
    # only dates and hours actually needed, with spatial interpolation halo.
    bins=defaultdict(list)
    for t in targets:
        if t["status"]!="environment_request_candidate":continue
        lat,lon=t["latitude"],t["longitude"]
        ix=min(179,math.floor((lon+180)/2));iy=min(89,math.floor((lat+90)/2))
        lo,hi=hourly_bounds(inv.utc(t["sample_time_utc"]));day=lo.replace(hour=0)
        while day<=hi:
            end=day+timedelta(hours=23)
            bins[ix,iy,day].append((t,max(lo,day),min(hi,end)))
            day+=timedelta(days=1)
    requests=[];links=[]
    for (ix,iy,day),rows in sorted(bins.items()):
        lo=min(r[1] for r in rows);hi=max(r[2] for r in rows)
        # Align halo outward to ERA5 quarter-degree grid; seam edges are
        # clipped and must be reviewed at sampling (never nearest land fill).
        west=max(-180.,math.floor(min(r[0]["longitude"] for r in rows)*4)/4-.25)
        east=min(180.,math.ceil(max(r[0]["longitude"] for r in rows)*4)/4+.25)
        south=max(-90.,math.floor(min(r[0]["latitude"] for r in rows)*4)/4-.25)
        north=min(90.,math.ceil(max(r[0]["latitude"] for r in rows)*4)/4+.25)
        require(hi>=lo and east>west and north>south,"Invalid environmental subset scope")
        for provider,p in sorted(PROVIDERS.items()):
            d=p["spacing"]
            # Conservative values-only estimate (double precision, one-cell
            # service rounding halo on both ends); not actual transfer bytes.
            cells=(math.ceil((east-west)/d)+3)*(math.ceil((north-south)/d)+3)
            count=round((hi-lo).total_seconds()/3600)+1
            r=dict(provider=provider,dataset=p["dataset"],day=day.date().isoformat(),start_utc=inv.iso(lo),stop_utc=inv.iso(hi),
                west=west,south=south,east=east,north=north,spacing_deg=d,depth_m=p["depth_m"],
                variables_json=json.dumps(list(p["variables"])),target_count=len(rows),
                estimated_field_bytes=cells*count*len(p["variables"])*8)
            rid=digest([PLAN_POLICY,r]);requests.append(dict(r,request_id=rid))
            links.extend(dict(request_id=rid,observation_id=t["observation_id"],provider=provider) for t,_,_ in rows)
    require(len({(r["request_id"],r["observation_id"]) for r in links})==len(links),"Duplicate environmental target links")
    return requests,links


def provider_request(r):
    """Machine-readable exact request, no credentials or provider calls."""
    lo,hi=inv.utc(r["start_utc"]),inv.utc(r["stop_utc"])
    vars=json.loads(r["variables_json"])
    if r["provider"]=="era5":
        return dict(dataset=r["dataset"],request=dict(product_type=["reanalysis"],variable=vars,
            year=[str(lo.year)],month=[f"{lo.month:02}"],day=[f"{lo.day:02}"],time=[f"{h:02}:00" for h in range(lo.hour,hi.hour+1)],
            area=[r["north"],r["west"],r["south"],r["east"]],data_format="netcdf",download_format="unarchived"))
    return dict(dataset_id=r["dataset"],variables=vars,minimum_longitude=r["west"],maximum_longitude=r["east"],
        minimum_latitude=r["south"],maximum_latitude=r["north"],start_datetime=r["start_utc"],end_datetime=r["stop_utc"],
        minimum_depth=0.,maximum_depth=0.,file_format="netcdf")


@counted_operation
def plan(root,inventory):
    root,roster,obs,pos,parents=open_parents(root,inventory)
    targets=target_rows(roster,obs,pos);requests,links=request_rows(targets)
    tables=dict(observation_targets=targets,requests=requests,request_targets=links)
    summary=dict(observations=len(targets),target_status=dict(Counter(r["status"] for r in targets)),
        time_basis=dict(Counter(r["time_basis"] for r in targets)),request_count=len(requests),
        providers={p:dict(requests=sum(r["provider"]==p for r in requests),
            estimated_field_bytes=sum(r["estimated_field_bytes"] for r in requests if r["provider"]==p)) for p in PROVIDERS},
        downloaded_bytes=0,environmental_samples=0,promoted_labels=0)
    extra={"provider_requests.json":[dict(request_id=r["request_id"],provider=r["provider"],parameters=provider_request(r)) for r in requests]}
    path,_=snapshots.publish(root,PLAN_FAMILY,PLAN_SCHEMA,dict(parents,policy=PLAN_POLICY),PLAN_SPECS,tables,summary,
        extras=extra,csv_tables=("observation_targets","requests","request_targets"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()),"Environmental request plan readback differs")
    return path,summary


def ocn_specs(roster):
    groups=defaultdict(list)
    for s in roster:groups[s["platform"],s["mode"],s["orbit"],s["take"]].append(s)
    out=[]
    for key,rs in sorted(groups.items()):
        lo=min(inv.utc(s["start_utc"]) for s in rs)-timedelta(hours=4)
        hi=max(inv.utc(s["stop_utc"]) for s in rs)+timedelta(hours=4)
        clause=("Collection/Name eq 'SENTINEL-1' and contains(Name,'_OCN_')"
            f" and ContentDate/Start le {inv.iso(hi)} and ContentDate/End ge {inv.iso(lo)}")
        # Use a union bounding rectangle only if all source footprints support
        # it. Time-only fallback is explicit and never establishes spatial support.
        bounds=[siblings.bbox(json.loads(s["footprint_json"])) for s in rs]
        if all(bounds):
            w=min(b[0] for b in bounds);s=min(b[1] for b in bounds);e=max(b[2] for b in bounds);n=max(b[3] for b in bounds)
            if e-w<180 and w<e and s<n:
                polygon=",".join(f"{x:.8f} {y:.8f}" for x,y in ((w,s),(e,s),(e,n),(w,n),(w,s)))
                clause+=f" and OData.CSC.Intersects(area=geography'SRID=4326;POLYGON(({polygon}))')"
        out.append(inv.make_query("nearby_OCN","ANY",":".join(key),clause,sorted(s["scene_id"] for s in rs)))
    return out


def ocn_link(source,asset,complete):
    a,b=inv.utc(source["start_utc"]),inv.utc(source["stop_utc"])
    c,d=inv.utc(asset["start_utc"]),inv.utc(asset["stop_utc"])
    gap=max(0.,(c-b).total_seconds(),(a-d).total_seconds())
    fp=inv.footprint_overlap(json.loads(source["footprint_json"]),json.loads(asset["footprint_json"]))
    same=all(source[k]==asset[k] for k in ("platform","mode","orbit","take"))
    candidate=complete and asset["status"]=="catalogue_candidate" and fp is True
    status=("query_incomplete" if not complete else asset["status"] if asset["status"]!="catalogue_candidate" else
        "footprint_review" if fp is None else "no_spatial_overlap" if fp is False else
        "outside_4h" if gap>14400 else "nearby_environment_candidate")
    return dict(gap_seconds=gap,midpoint_delta_seconds=(c+(d-c)/2-(a+(b-a)/2)).total_seconds(),footprint_overlap=fp,
        same_take=same,within_1h=bool(candidate and gap<=3600),within_4h=bool(candidate and gap<=14400),status=status)


def build_ocn(roster,specs,results):
    byid=sv.index(roster,lambda r:r["scene_id"]);assets={};queries=[];links=[];coverage=[]
    require([r["query_id"] for r in results]==[s["query_id"] for s in specs],"Nearby OCN query roster differs")
    for s,r in zip(specs,results):
        invalid=r["invalid_rows"];local={}
        for page in r["pages"]:
            for entry in page["entries"]:
                try:a=inv.normalized(entry)
                except (ValueError,TypeError,OverflowError):a=None
                if not a or a["kind"]!="OCN":invalid+=1;continue
                aid=a["asset_id"]
                if aid in local or (aid in assets and assets[aid]!=a):invalid+=1;continue
                local[aid]=a;assets[aid]=a
        complete=r["status"]=="complete" and not invalid
        queries.append(dict(query_id=s["query_id"],kind=s["kind"],platform=s["platform"],scope=s["scope"],url=s["url"],
            status="complete" if complete else "invalid_catalogue_rows" if invalid else r["status"],pages=len(r["pages"]),
            returned_rows=sum(p["returned_rows"] for p in r["pages"]),invalid_rows=invalid,queried_utc=r["queried_utc"]))
        for sid in s["scene_ids"]:
            rr=[]
            for aid,a in sorted(local.items()):
                v=ocn_link(byid[sid],a,complete);rr.append(v)
                links.append(dict(link_id=digest([s["query_id"],sid,aid]),query_id=s["query_id"],scene_id=sid,asset_id=aid,**v))
            one=sum(v["within_1h"] for v in rr);four=sum(v["within_4h"] for v in rr)
            status="incomplete_query" if not complete else "candidate" if four else "spatial_or_access_review" if any(
                v["status"] not in ("no_spatial_overlap","outside_4h") for v in rr) else "no_candidate_in_scope"
            coverage.append(dict(scene_id=sid,scope=byid[sid]["scope"],query_id=s["query_id"],complete=complete,candidates_1h=one,candidates_4h=four,status=status))
    require(len(coverage)==len(roster)==len({r["scene_id"] for r in coverage}),"Nearby OCN coverage differs")
    tables=dict(queries=queries,assets=[assets[k] for k in sorted(assets)],links=links,coverage=coverage)
    aids={r["asset_id"] for r in links if r["within_4h"]}
    summary=dict(source_products=len(roster),queries=len(queries),incomplete_queries=sum(q["status"]!="complete" for q in queries),
        catalogue_assets=len(assets),candidate_sources_1h=sum(r["candidates_1h"]>0 for r in coverage),
        candidate_sources_4h=sum(r["candidates_4h"]>0 for r in coverage),candidate_assets_4h=len(aids),
        candidate_bytes=sum(assets[k]["catalogue_bytes"] or 0 for k in aids),coverage_status=dict(Counter(r["status"] for r in coverage)),
        downloaded_bytes=0,promoted_labels=0)
    return tables,summary


@counted_operation
def discover_ocn(root,inventory,*,lookup=False,replay=None,workers=4,fetcher=cdse.fetch_catalogue):
    root=acq.filesystem_root(Path(root));p,m,roster,_,_=discovery.open_inventory(root,inventory)
    specs=ocn_specs(roster);parents=dict(inventory=ov.ref(root,p),policy=OCN_POLICY,query_specs_sha256=digest(specs))
    require(type(workers) is int and 1<=workers<=4,"Catalogue workers must be 1–4")
    if not lookup and replay is None:return None,dict(source_products=len(roster),queries=len(specs),downloaded_bytes=0)
    if replay is not None:
        require(not lookup,"Choose lookup or replay")
        path=ov.owned(root,replay,OCN_FAMILY,direct=True);man=bulk._plain_manifest(path,OCN_SCHEMA)
        require(man["identity"]["parents"]==parents and read_json(path/"query_specs.json")==specs,"Nearby OCN replay lineage differs")
        results=read_json(path/"catalogue_evidence.json")
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results=list(progress(pool.map(lambda s:inv.lookup(s,fetcher),specs),total=len(specs),desc="Nearby OCN catalogue",quiet=True))
    tables,summary=build_ocn(roster,specs,results)
    if replay is None:
        path,_=snapshots.publish(root,OCN_FAMILY,OCN_SCHEMA,parents,OCN_SPECS,tables,summary,
            extras={"query_specs.json":specs,"catalogue_evidence.json":results},csv_tables=tuple(OCN_SPECS))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Nearby OCN readback differs")
    return path,summary
