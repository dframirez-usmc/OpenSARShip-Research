"""Bounded, metadata-only additional product discovery; no download or label writer.

Catalogue matches are nominations, not authenticated availability, verified
orbit coverage, ETAD applicability, or accepted vessel correspondence.
"""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, parse_qs
from uuid import UUID

from .. import acquisition as acq
from ..ossdd import cdse as prior, vtor as ov
from ..products import SENTINEL1_PATTERN, POLARIZATION_MAP
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, cdse, metadata, release_review, siblings, snapshots, supplemental, supplemental_projection as sp, supplemental_verification as cv, spatial_vtor as sv
from .planning import stamp

SCHEMA = "opensarship-sentinel1-enrichment-inventory-v1"
FAMILY = ("enhancements", "sentinel1", "enrichment_inventory")
POLICY = "Metadata-only exact platform/time/take nominations; orbit filename validity with 60 s planning margin; no downloads, correction, or label promotion."
PAGE_SIZE = 100
MAX_PAGES = 5
ORBIT_MARGIN = timedelta(seconds=60)
ORBIT = re.compile(r"^(S1[A-Z])_[A-Z0-9]+_AUX_POEORB_[A-Z0-9]+_(\d{8}T\d{6})_V(\d{8}T\d{6})_(\d{8}T\d{6})(?:\.EOF(?:\.zip)?)?$")
AUX_SCENE = re.compile(r"^(S1[A-Z])_([A-Z0-9]{2})_(OCN__2S|ETA__AX)(DV|DH|SV|SH)_(\d{8}T\d{6})_(\d{8}T\d{6})_(\d{6})_([0-9A-F]{6})_([0-9A-F]{4})$")
KINDS = ("AUX_POEORB", "OCN", "ETAD", "alternate_GRD")
SPECS = {
    "source_products": "scene_id:s uuid:s scope:s platform:s mode:s orbit:s take:s product_type:s product_code:s polarizations:s start_utc:s stop_utc:s footprint_json:s",
    "discovery_queries": "query_id:s kind:s platform:s scope:s url:s status:s pages:i returned_rows:i invalid_rows:i queried_utc:s",
    "product_inventory": "asset_id:s uuid:s name:s kind:s platform:s mode:s orbit:s take:s product_code:s polarizations:s start_utc:s stop_utc:s generation_utc:s catalogue_bytes:i online:b footprint_json:s checksums_json:s status:s",
    "product_links": "link_id:s query_id:s scene_id:s asset_id:s kind:s status:s overlap_seconds:f source_fraction:f polarization_match:b footprint_overlap:b",
    "source_coverage": "scene_id:s kind:s status:s complete_queries:i total_queries:i candidate_assets:i nominated_assets:i",
    "acquisition_nominations": "asset_id:s kind:s name:s uuid:s catalogue_bytes:i linked_products:i status:s",
}


def utc(value):
    require(isinstance(value, str), "Missing UTC timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(result.tzinfo is not None, "UTC offset required")
    return result.astimezone(timezone.utc)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def identity(row, cat, scope, footprints):
    sid = row["scene_id"]
    m = siblings.fields(sid)
    require(cat["scene_id"] == sid and cat["status"] == "eligible", "Unresolved original catalogue identity")
    r = cat["record"]
    a, b = utc(r["content_start"]), utc(r["content_end"])
    require(a < b, "Invalid original sensing interval")
    return dict(scene_id=sid, uuid=r["id"], scope=scope, platform=m["satellite"],
                mode=m["acquisition_mode"], orbit=m["absolute_orbit"], take=m["data_take_id"],
                product_type=row["product_type"], product_code=m["product_code"],
                polarizations=",".join(sorted(POLARIZATION_MAP[m["polarization_code"]])),
                start_utc=iso(a), stop_utc=iso(b), footprint_json=json.dumps(footprints.get(sid), sort_keys=True))


def open_inputs(root, review_path):
    """Verify exact closeout lineage (no original imagery reopening)."""
    root = acq.filesystem_root(Path(root))
    rp = ov.owned(root, review_path, release_review.FAMILY, direct=True)
    rm = bulk._plain_manifest(rp, release_review.SCHEMA)
    rpar = rm["identity"]["parents"]
    require(rpar["policy"] == release_review.POLICY, "Closeout policy differs")
    cp = ov.owned(root, rpar["context"]["path"], cv.BATCH_FAMILY, direct=True)
    cm = bulk._plain_manifest(cp, cv.BATCH_SCHEMA)
    require(ov.ref(root, cp) == rpar["context"], "Context parent differs")
    cpar = cm["identity"]["parents"]
    require(cpar["policy"] == cv.POLICY and cpar["projection"] == rpar["projection"], "Context lineage differs")
    pp = ov.owned(root, rpar["projection"]["path"], sp.FAMILY, direct=True)
    pm = bulk._plain_manifest(pp, sp.SCHEMA)
    require(ov.ref(root, pp) == rpar["projection"], "Projection parent differs")
    ppar = pm["identity"]["parents"]
    require(ppar["spatial_vtor"] == rpar["spatial_vtor"] and ppar["policy"]==sp.POLICY and ppar["scope"]=="all" and cpar["selected_scene"] is None, "Spatial/projection scope differs")
    mp=ov.owned(root,ppar["metadata"]["path"],metadata.SUPPLEMENTAL_FAMILY,direct=True)
    mm=bulk._plain_manifest(mp,metadata.SUPPLEMENTAL_SCHEMA)
    require(ov.ref(root,mp)==ppar["metadata"] and mm["identity"]["parents"]["supplemental_plan"]==ppar["supplemental_plan"],"Supplemental metadata lineage differs")
    graph = sv.Component(root, rpar["spatial_vtor"]["path"])
    require(graph.ref == rpar["spatial_vtor"], "Spatial manifest differs")
    plan = bulk.open_plan(root, graph.manifest["identity"]["parents"]["plan"]["path"])
    require(bulk._plan_ref(root, plan) == graph.manifest["identity"]["parents"]["plan"], "Canonical plan differs")
    sup = supplemental.open_plan(root, ppar["supplemental_plan"]["path"])
    require(bulk._plan_ref(root, sup) == ppar["supplemental_plan"], "Supplemental plan differs")
    sm = read_json(sup["path"] / "manifest.json")["identity"]
    require(sm["canonical_plan"] == bulk._plan_ref(root, plan) and sm["spatial_vtor"] == graph.ref, "Supplemental parent lineage differs")
    groups = read_json(root / sm["siblings"]["path"] / "catalogue_groups.json")
    footprints = {r["scene_id"]: r.get("geo_footprint") for g in groups for r in g["records"]}
    roster = sorted([identity(r, c, scope, footprints)
                     for p, scope in ((plan, "canonical"), (sup, "supplemental"))
                     for r, c in zip(p["rows"], p["records"])], key=lambda x:x["scene_id"])
    require(len(roster) == len(plan["rows"]) + len(sup["rows"]) == len({r["scene_id"] for r in roster}) == len({r["uuid"] for r in roster}), "Original roster differs")
    require({r["scene_id"] for r in roster if r["scope"] == "canonical"} == {r["scene_id"] for r in graph.read("products").to_pylist()}, "Spatial product roster differs")
    require(read_json(rp / "summary.json")["ready_for_scientific_review"], "Use completed closeout review")
    scenes=sv.rows(cp,"scenes")
    require(len(scenes)==len({r["scene_id"] for r in scenes}) and all(r["status"]=="source_checkpoint_complete" for r in scenes)
            and {r["scene_id"] for r in scenes} == {r["scene_id"] for r in roster if r["scope"] == "supplemental"}, "Supplemental checkpoint roster differs")
    return root, roster, dict(review=ov.ref(root, rp), context=ov.ref(root, cp), projection=ov.ref(root, pp),
                              spatial_vtor=graph.ref, supplemental_metadata=ov.ref(root,mp), canonical_plan=bulk._plan_ref(root, plan), supplemental_plan=bulk._plan_ref(root, sup)), graph, rp, cp


def query_specs(roster):
    """One orbit query per platform/validity-start day, one per data take."""
    needs = defaultdict(set)
    takes = defaultdict(list)
    for r in roster:
        start, stop = utc(r["start_utc"]), utc(r["stop_utc"])
        # Daily POEORB files cover about 26 h. Search starts up to two days
        # earlier and through the padded end date, including midnight cases.
        day = (start - ORBIT_MARGIN).date() - timedelta(days=2)
        last = (stop + ORBIT_MARGIN).date()
        while day <= last:
            needs[r["platform"], day.strftime("%Y%m%d")].add(r["scene_id"])
            day += timedelta(days=1)
        takes[r["platform"], r["mode"], r["orbit"], r["take"]].append(r)
    specs = []
    for (sat, day), ids in sorted(needs.items()):
        clause = f"Collection/Name eq 'SENTINEL-1' and startswith(Name,'{sat}_') and contains(Name,'_AUX_POEORB_') and contains(Name,'_V{day}T')"
        specs.append(make_query("orbit", sat, day, clause, sorted(ids)))
    for key, rs in sorted(takes.items()):
        sat, mode, orbit, take = key
        a = min(utc(r["start_utc"]) for r in rs) - timedelta(seconds=2)
        b = max(utc(r["stop_utc"]) for r in rs) + timedelta(seconds=2)
        clause = (f"Collection/Name eq 'SENTINEL-1' and startswith(Name,'{sat}_{mode}_') "
                  f"and contains(Name,'_{orbit}_{take}_') and ContentDate/Start lt {iso(b)} and ContentDate/End gt {iso(a)}")
        specs.append(make_query("take", sat, ":".join(key), clause, sorted(r["scene_id"] for r in rs)))
    return specs


def make_query(kind, platform, scope, clause, ids):
    return dict(query_id=digest([kind,scope,clause,ids]), kind=kind, platform=platform,
                scope=scope, clause=clause, scene_ids=ids, url=prior.ENDPOINT+"?"+urlencode({"$filter":clause,"$top":PAGE_SIZE,"$orderby":"Name asc"}))


def next_page(spec, link, offset):
    """Never follow arbitrary provider URLs; rebuild a validated OData page."""
    a = urlsplit(link)
    b = urlsplit(prior.ENDPOINT)
    q = parse_qs(a.query, keep_blank_values=True)
    require((a.scheme, a.netloc, a.path) == (b.scheme,b.netloc,b.path) and not a.fragment, "Unexpected pagination endpoint")
    require(set(q) <= {"$filter","$top","$skip","$orderby"} and q.get("$filter") == [spec["clause"]] and q.get("$skip") == [str(offset)], "Unexpected pagination scope")
    return spec["url"]+"&"+urlencode({"$skip":offset})


def sanitize(item):
    """Allowlist typed catalogue evidence only, retaining raw page hash separately."""
    require(isinstance(item,dict), "Invalid catalogue item")
    name = item.get("Name")
    require(isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,200}",name), "Invalid catalogue name")
    uid = item.get("Id")
    try:
        uid = str(UUID(uid))
    except (TypeError, ValueError, AttributeError):
        uid = None
    size=item.get("ContentLength")
    content=item.get("ContentDate") or {}
    require(isinstance(content,dict),"Invalid catalogue dates")
    dates={}
    for field in ("Start","End"):
        try: dates[field]=iso(utc(content.get(field)))
        except (ValueError,TypeError,OverflowError): dates[field]=None
    return dict(name=name,uuid=uid,catalogue_bytes=size if type(size) is int and size>0 else None,
                online=item.get("Online") if type(item.get("Online")) is bool else None,
                content_start=dates["Start"],content_stop=dates["End"],
                footprint=siblings.catalogue_footprint(item),checksums=cdse.checksums(item))


def lookup(spec, fetcher=cdse.fetch_catalogue, sleep=time.sleep):
    url=spec["url"]; pages=[]; offset=0; invalid=0; status="complete"
    for _ in range(MAX_PAGES):
        for attempt in range(3):
            try:
                raw=fetcher(url); obj=json.loads(raw)
                require(isinstance(obj,dict) and isinstance(obj.get("value"),list) and len(obj["value"])<=PAGE_SIZE,"Invalid bounded catalogue response")
                status="complete"; break
            except HTTPError as exc:
                status=f"http_{exc.code}"
                if exc.code not in cdse.RETRYABLE: break
            except (URLError,TimeoutError,OSError): status="network_unavailable"
            except (ValueError,TypeError,OverflowError): status="invalid_catalogue_response"; break
            if attempt<2: sleep(2**attempt)
        if status!="complete": break
        entries=[]
        for item in obj["value"]:
            try: entries.append(sanitize(item))
            except (ValueError,TypeError,AttributeError): invalid+=1
        count=len(obj["value"]);offset+=count
        pages.append(dict(raw_sha256=hashlib.sha256(raw).hexdigest(),returned_rows=count,entries=entries))
        link=obj.get("@odata.nextLink") or obj.get("@OData.nextLink")
        if not link: break
        try:
            require(count>0 and isinstance(link,str),"Empty or malformed next page")
            url=next_page(spec,link,offset)
        except (ValueError,TypeError): status="incomplete_pagination"; break
    else: status="page_cap"
    if invalid and status=="complete": status="invalid_catalogue_rows"
    return dict(query_id=spec["query_id"],status=status,queried_utc=cdse.now(),pages=pages,invalid_rows=invalid)


def normalized(record):
    name=record["name"]; stem=name.removesuffix(".SAFE")
    orbit=ORBIT.fullmatch(name); other=AUX_SCENE.fullmatch(stem); grd=SENTINEL1_PATTERN.fullmatch(stem)
    if orbit:
        sat,gen,a,b=orbit.groups()
        kind="AUX_POEORB";mode=orb=take=code=pol=None;generation=iso(stamp(gen))
    elif other:
        sat,mode,code,pc,a,b,orb,take,_=other.groups()
        kind="OCN" if code.startswith("OCN") else "ETAD";pol=",".join(sorted(POLARIZATION_MAP[pc]));generation=None
    elif grd and grd["product_code"].startswith("GRD") and grd["processing_level"]=="1" and grd["product_class"]=="S":
        sat,mode,orb,take,code,pc,a,b=(grd[k] for k in ("satellite","acquisition_mode","absolute_orbit","data_take_id","product_code","polarization_code","start_time","stop_time"))
        kind="alternate_GRD";pol=",".join(sorted(POLARIZATION_MAP[pc]));generation=None
    else: return None
    start,stop=stamp(a),stamp(b)
    require(start<stop,"Invalid named interval")
    # Do not equate nominal filename coverage to OSV or ETAD burst validity.
    status="catalogue_candidate" if record["uuid"] and record["online"] is True and record["catalogue_bytes"] else "catalogue_access_or_size_review"
    if kind!="AUX_POEORB":
        try:
            require(all(0 <= (utc(record[key])-dt).total_seconds()<1 for key,dt in (("content_start",start),("content_stop",stop))), "Catalogue sensing dates conflict")
        except (ValueError,TypeError): status="catalogue_time_review"
    return dict(asset_id=digest(["cdse",record["uuid"],name]),uuid=record["uuid"],name=name,kind=kind,platform=sat,mode=mode,orbit=orb,take=take,
                product_code=code,polarizations=pol,start_utc=iso(start),stop_utc=iso(stop),generation_utc=generation,
                catalogue_bytes=record["catalogue_bytes"],online=record["online"],footprint_json=json.dumps(record["footprint"],sort_keys=True),
                checksums_json=json.dumps(record["checksums"],sort_keys=True),status=status)


def footprint_overlap(a,b):
    """Positive polygon intersection in unwrapped longitude/latitude; not metric area."""
    from shapely.geometry import shape
    from shapely.errors import GEOSException
    def unwrap(g,center):
        def ring(rs):
            out=[]
            for lon,lat in rs:
                ref=out[-1][0] if out else center
                out.append((ref+(lon-ref+180)%360-180,lat))
            return out
        polygons=[g["coordinates"]] if g["type"]=="Polygon" else g["coordinates"]
        return shape({"type":"MultiPolygon","coordinates":[[ring(r) for r in p] for p in polygons]})
    if not a or not b:return None
    try:
        poly=a["coordinates"] if a["type"]=="Polygon" else a["coordinates"][0]
        center=poly[0][0][0]
        g,h=unwrap(a,center),unwrap(b,center)
        if not g.is_valid or not h.is_valid or g.is_empty or h.is_empty:return None
        return g.intersection(h).area>0
    except (ValueError,TypeError,KeyError,IndexError,GEOSException):return None


def classify(source, asset, complete):
    a,b=utc(source["start_utc"]),utc(source["stop_utc"])
    c,d=utc(asset["start_utc"]),utc(asset["stop_utc"])
    overlap=max(0.,(min(b,d)-max(a,c)).total_seconds())
    fraction=overlap/(b-a).total_seconds()
    pol=None if asset["kind"]=="AUX_POEORB" else source["polarizations"]==asset["polarizations"]
    fp=None if asset["kind"]=="AUX_POEORB" else footprint_overlap(json.loads(source["footprint_json"]),json.loads(asset["footprint_json"]))
    if not complete: status="query_incomplete"
    elif asset["status"]!="catalogue_candidate":status=asset["status"]
    elif asset["kind"]=="AUX_POEORB":
        status="orbit_validity_candidate" if c<=a-ORBIT_MARGIN and d>=b+ORBIT_MARGIN else "orbit_coverage_review"
    elif asset["kind"]=="ETAD" and source["product_type"]!="SLC":status="not_applicable_grd"
    elif not overlap:status="no_temporal_overlap"
    elif asset["kind"]=="alternate_GRD" and (source["product_type"]!="GRD" or source["product_code"]==asset["product_code"]):status="not_alternate_resolution"
    elif not pol:status="polarization_review"
    elif fp is not True:status="footprint_review"
    elif fraction<0.90:status="partial_temporal_overlap"
    else:status="etad_lineage_review" if asset["kind"]=="ETAD" else "same_take_candidate"
    return dict(status=status,overlap_seconds=overlap,source_fraction=fraction,polarization_match=pol,footprint_overlap=fp)


def cog_variant(name):
    """A known CDSE representation, not a complementary native resolution."""
    if not name.endswith("_COG.SAFE"):return False
    m=SENTINEL1_PATTERN.fullmatch(name.removesuffix("_COG.SAFE"))
    return bool(m and m["product_code"].startswith("GRD") and m["processing_level"]=="1" and m["product_class"]=="S")


def build(roster,specs,results):
    """Normalize complete scope and preserve alternatives; nominate no ambiguous UUIDs."""
    byid={r["scene_id"]:r for r in roster}
    existing={r["scene_id"]:r["uuid"] for r in roster}; existing_uuids=set(existing.values())
    require(len(results)==len(specs) and [r["query_id"] for r in results]==[s["query_id"] for s in specs],"Discovery query roster differs")
    assets={}; query_assets={}; queries=[]; links=[]; scopes=defaultdict(list)
    for s,r in zip(specs,results):
        selected=set(); encountered=set(); invalid=r["invalid_rows"]
        for page in r["pages"]:
            for entry in page["entries"]:
                rowkey=(entry["uuid"],entry["name"])
                if rowkey in encountered:invalid+=1
                encountered.add(rowkey)
                # Targeted v2 queries explicitly exclude known COG representations.
                # Legacy broad-query semantics stay unchanged for v1 replay.
                if s["kind"]=="alternate_GRD" and cog_variant(entry["name"]):
                    m=SENTINEL1_PATTERN.fullmatch(entry["name"].removesuffix("_COG.SAFE"))
                    if ":".join(m[k] for k in ("satellite","acquisition_mode","absolute_orbit","data_take_id"))!=s["scope"]:invalid+=1
                    continue
                try: asset=normalized(entry)
                except (ValueError,TypeError,OverflowError):invalid+=1;continue
                if asset is None:
                    if s["kind"] not in ("orbit","take") or any(x in entry["name"] for x in ("_AUX_POEORB_","_OCN_","_ETA_","_GRD")):invalid+=1
                    continue
                stem=asset["name"].removesuffix(".SAFE")
                if stem in existing and asset["uuid"]==existing[stem]:continue
                if stem in existing or asset["uuid"] in existing_uuids:asset["status"]="catalogue_conflict"
                if (s["kind"]=="orbit" and (asset["kind"]!="AUX_POEORB" or asset["platform"]!=s["platform"] or s["scope"] != asset["start_utc"].replace("-","")[:8])) or (s["kind"]!="orbit" and (asset["kind"]=="AUX_POEORB" or ":".join(asset[k] for k in ("platform","mode","orbit","take"))!=s["scope"] or (s["kind"]!="take" and asset["kind"]!=s["kind"]))):
                    invalid+=1;continue
                aid=asset["asset_id"]
                if aid in assets and assets[aid]!=asset:
                    assets[aid]["status"]="catalogue_conflict"
                else:assets[aid]=asset
                selected.add(aid)
        qstatus=r["status"] if not invalid or r["status"]!="complete" else "invalid_catalogue_rows"
        queries.append(dict(query_id=s["query_id"],kind=s["kind"],platform=s["platform"],scope=s["scope"],url=s["url"],
                            status=qstatus,pages=len(r["pages"]),returned_rows=sum(p["returned_rows"] for p in r["pages"]),invalid_rows=invalid,queried_utc=r["queried_utc"]))
        query_assets[s["query_id"]]=selected
    uuid_assets=defaultdict(set);name_assets=defaultdict(set)
    for aid,v in assets.items():
        if v["uuid"]:uuid_assets[v["uuid"]].add(aid)
        name_assets[v["name"]].add(aid)
    for aid,v in assets.items():
        if len(uuid_assets[v["uuid"]])>1 or len(name_assets[v["name"]])>1:v["status"]="catalogue_conflict"
    nominated=defaultdict(set); linked=defaultdict(list)
    for s,q in zip(specs,queries):
        for sid in s["scene_ids"]:
            source=byid[sid]
            kinds=("AUX_POEORB",) if s["kind"]=="orbit" else KINDS[1:] if s["kind"]=="take" else (s["kind"],)
            for kind in kinds:scopes[sid,kind].append(q["status"])
            for aid in sorted(query_assets[s["query_id"]]):
                asset=assets[aid];kind=asset["kind"]
                vals=classify(source,asset,q["status"]=="complete")
                link=dict(link_id=digest([s["query_id"],sid,aid]),query_id=s["query_id"],scene_id=sid,asset_id=aid,kind=kind,**vals)
                links.append(link);linked[sid,kind].append(link)
    coverage=[]
    for (sid,kind),qs in sorted(scopes.items()):
        rs=linked[sid,kind]; cands={r["asset_id"] for r in rs}
        eligible={r["asset_id"] for r in rs if r["status"] in ("orbit_validity_candidate","same_take_candidate")}
        complete=all(q=="complete" for q in qs)
        # Do not nominate from incomplete scopes or choose among alternative generations.
        status=("incomplete_query_scope" if not complete else "multiple_candidates_review" if len(eligible)>1 else
                "single_nomination" if len(eligible)==1 else "candidate_review" if cands else "no_catalogue_match")
        if kind=="ETAD" and byid[sid]["product_type"]!="SLC":status="not_applicable_GRD"
        if kind=="alternate_GRD" and byid[sid]["product_type"]!="GRD":status="not_applicable_SLC"
        if status=="single_nomination":
            for aid in eligible:nominated[aid].add(sid)
        coverage.append(dict(scene_id=sid,kind=kind,status=status,complete_queries=sum(q=="complete" for q in qs),total_queries=len(qs),candidate_assets=len(cands),nominated_assets=int(status=="single_nomination")))
    nominations=[dict(asset_id=aid,kind=assets[aid]["kind"],name=assets[aid]["name"],uuid=assets[aid]["uuid"],catalogue_bytes=assets[aid]["catalogue_bytes"],linked_products=len(ids),status="review_required_no_download") for aid,ids in sorted(nominated.items())]
    tables=dict(source_products=roster,discovery_queries=queries,product_inventory=[assets[k] for k in sorted(assets)],product_links=links,source_coverage=coverage,acquisition_nominations=nominations)
    summary=dict(source_products=len(roster),data_takes=len({(r["platform"],r["mode"],r["orbit"],r["take"]) for r in roster}),queries=len(queries),complete_queries=sum(q["status"]=="complete" for q in queries),incomplete_queries=sum(q["status"]!="complete" for q in queries),assets=len(assets),nominations=len(nominations),nominated_catalogue_bytes=sum(r["catalogue_bytes"] for r in nominations),downloaded_bytes=0,promoted_labels=0)
    for kind in KINDS:
        kind_assets=[v for v in assets.values() if v["kind"]==kind]
        summary[kind]={"assets":len(kind_assets),"coverage":dict(sorted(Counter(r["status"] for r in coverage if r["kind"]==kind).items())),
                       "catalogue_known_bytes_all_candidate_rows":sum(r["catalogue_bytes"] or 0 for r in kind_assets),
                       "unknown_size_assets":sum(r["catalogue_bytes"] is None for r in kind_assets),
                       "nominated_bytes":sum(r["catalogue_bytes"] for r in nominations if r["kind"]==kind)}
    return tables,summary


@counted_operation
def run(root,review_path,*,mode="preview",replay=None,workers=4,fetcher=cdse.fetch_catalogue):
    root,roster,parents,_,_,_=open_inputs(root,review_path)
    specs=query_specs(roster)
    if mode=="preview":
        return None,dict(source_products=len(roster),canonical_products=sum(r["scope"]=="canonical" for r in roster),supplemental_products=sum(r["scope"]=="supplemental" for r in roster),queries=len(specs),query_types=dict(Counter(s["kind"] for s in specs)),downloaded_bytes=0)
    require(type(workers) is int and 1<=workers<=4,"Catalogue workers must be 1–4")
    require(mode in ("lookup","replay"),"Unknown inventory mode")
    parents=dict(parents,policy=POLICY,query_specs_sha256=digest(specs))
    if mode=="replay":
        path=ov.owned(root,replay,FAMILY,direct=True)
        manifest=bulk._plain_manifest(path,SCHEMA)
        require(manifest["identity"]["parents"]==parents,"Inventory replay parents differ")
        results=read_json(path/"catalogue_evidence.json")
        require(read_json(path/"query_specs.json")==specs and manifest["identity"]["extras"]=={"catalogue_evidence.json":digest(results),"query_specs.json":digest(specs)},"Inventory query evidence differs")
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results=list(progress(pool.map(lambda s:lookup(s,fetcher),specs),total=len(specs),desc="Additional product catalogue",quiet=True))
    tables,summary=build(roster,specs,results)
    if mode!="replay":
        path,_=snapshots.publish(root,FAMILY,SCHEMA,parents,SPECS,tables,summary,extras={"catalogue_evidence.json":results,"query_specs.json":specs},csv_tables=tuple(SPECS))
    require(all(sv.rows(path,n)==rows for n,rows in tables.items()) and read_json(path/"summary.json")==summary,"Inventory deterministic readback differs")
    return path,summary
