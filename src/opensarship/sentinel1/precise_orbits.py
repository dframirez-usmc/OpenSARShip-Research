"""Manifest-bound POEORB acquisition and independent ECEF orbit diagnostics.

Original payloads are retained byte-for-byte, whether CDSE returns an EOF or a
single-member ZIP. Nomination, local integrity, provider checksum evidence and
usable interpolation coverage remain distinct. No geometry/label is replaced.
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from uuid import UUID, uuid4
import zipfile

import numpy as np

from .. import acquisition as acq
from ..ossdd.acquisition import directory, check_file
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import acquisition, bulk, cdse, enrichment_discovery as discovery, enrichment_inventory as inv, metadata, snapshots, spatial_vtor as sv
from .planning import stamp

FAMILY=("enhancements","sentinel1","precise_orbits")
SCHEMA="opensarship-sentinel1-precise-orbits-v1"
RECEIPT="opensarship-sentinel1-poeorb-payload-v1"
POLICY="Exact v1 nominations; immutable EOF or single-member ZIP; UTC ECEF nominal OSVs; bracketed cubic Hermite, maximum 60 s gap; no extrapolation or correction."
MAX_PAYLOAD=16*1024**2
MAX_STANDING_BUDGET=100_000_000_000
MAX_GAP=60.
RESERVE=64*1024**2
SPECS={
    "orbit_assets":"asset_id:s name:s uuid:s status:s failure_type:s catalogue_bytes:i archive_bytes:i archive_sha256:s eof_sha256:s receipt_sha256:s receipt_path:s representation:s provider_checksum_status:s validity_start_utc:s validity_stop_utc:s frame:s time_reference:s osv_count:i nominal_osvs:i max_gap_s:f",
    "source_orbits":"scene_id:s asset_id:s status:s source_start_utc:s source_stop_utc:s required_start_utc:s required_stop_utc:s left_osv_utc:s right_osv_utc:s bracket_max_gap_s:f",
    "orbit_vectors":"asset_id:s eof_sha256:s ordinal:i xpath:s time_utc:s absolute_orbit:i quality:s x_m:f y_m:f z_m:f vx_m_s:f vy_m_s:f vz_m_s:f",
}

@dataclass(frozen=True)
class OrbitProduct:
    scene_id:str
    uuid:str
    snapshot_bytes:int


def utc_eof(value):
    require(isinstance(value,str) and value.startswith("UTC="),"Missing EOF UTC time reference")
    text=value[4:]
    d=datetime.fromisoformat(text)
    require(d.tzinfo is None or d.utcoffset().total_seconds()==0,"Unexpected EOF time zone")
    return d.replace(tzinfo=timezone.utc)


def child(node,name):
    found=metadata.children(node,name)
    require(len(found)==1,"Missing or duplicate EOF field: "+name)
    return found[0]


def value(node,name):
    text=child(node,name).text
    require(isinstance(text,str) and bool(text.strip()),"Empty EOF field: "+name)
    return text.strip()


def parse_eof(raw,name):
    """Validate product/header identity, coordinate conventions and OSV support."""
    require(0<len(raw)<=MAX_PAYLOAD,"EOF XML exceeds bounded size")
    match=inv.ORBIT.fullmatch(name)
    require(match is not None,"Not an exact POEORB filename")
    sat,gen,start,stop=match.groups()
    wanted=name.removesuffix(".zip").removesuffix(".EOF")
    xml=metadata.parse_xml(raw)
    require(xml.tag.split("}")[-1]=="Earth_Explorer_File","Unexpected EOF root")
    h=child(xml,"Earth_Explorer_Header"); fixed=child(h,"Fixed_Header"); var=child(h,"Variable_Header")
    require(value(fixed,"File_Name").removesuffix(".EOF")==wanted and value(fixed,"Mission")=="Sentinel-1"+sat[-1]
            and value(fixed,"File_Type")=="AUX_POEORB","EOF header identity differs from catalogue")
    v=child(fixed,"Validity_Period")
    a,b=utc_eof(value(v,"Validity_Start")),utc_eof(value(v,"Validity_Stop"))
    require((a,b)==(stamp(start),stamp(stop)) and a<b,"EOF validity differs from filename")
    frame,reference=value(var,"Ref_Frame"),value(var,"Time_Reference")
    require(frame=="EARTH_FIXED" and reference=="UTC","Unsupported EOF coordinate or time reference")
    lst=child(child(xml,"Data_Block"),"List_of_OSVs")
    entries=metadata.children(lst,"OSV")
    require(2<=len(entries)<=50000 and len(entries)==len(lst) and int(lst.attrib.get("count","-1"))==len(entries),"EOF OSV count differs")
    rows=[];last=None
    for i,o in enumerate(entries,1):
        t=utc_eof(value(o,"UTC"))
        require(last is None or t>last,"EOF OSV times are not strictly increasing")
        last=t
        vals=[]
        for tag in ("X","Y","Z","VX","VY","VZ"):
            e=child(o,tag);v=float(e.text)
            require(e.attrib.get("unit")==("m/s" if tag.startswith("V") else "m") and math.isfinite(v),"Invalid EOF OSV units or numeric value")
            vals.append(v)
        require(6e6<math.hypot(*vals[:3])<8e6 and 5e3<math.hypot(*vals[3:])<9e3,"EOF OSV magnitude outside conservative Sentinel-1 bounds")
        rows.append(dict(ordinal=i,xpath=f"/Earth_Explorer_File/Data_Block/List_of_OSVs/OSV[{i}]",time_utc=inv.iso(t),
            absolute_orbit=int(value(o,"Absolute_Orbit")),quality=value(o,"Quality"),
            **dict(zip(("x_m","y_m","z_m","vx_m_s","vy_m_s","vz_m_s"),vals))))
    times=[inv.utc(r["time_utc"]) for r in rows]
    gaps=[(d-c).total_seconds() for c,d in zip(times,times[1:])]
    return dict(validity_start_utc=inv.iso(a),validity_stop_utc=inv.iso(b),frame=frame,time_reference=reference,
        osv_count=len(rows),nominal_osvs=sum(r["quality"]=="NOMINAL" for r in rows),max_gap_s=max(gaps)),rows


def read_payload(path,name):
    check_file(path)
    require(path.is_file() and 0<path.stat().st_size<=MAX_PAYLOAD,"Missing or oversized POEORB payload")
    member=name.removesuffix(".zip")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            files=z.infolist()
            require(len(files)==1 and files[0].filename==member and 0<files[0].file_size<=MAX_PAYLOAD
                    and not files[0].is_dir() and not files[0].flag_bits&1,"Unexpected POEORB ZIP member roster")
            raw=z.read(files[0]) # bounded declared member size, CRC checked by zipfile
        kind="single_eof_zip"
    else:
        raw=path.read_bytes()
        kind="raw_eof"
    header,rows=parse_eof(raw,name)
    return raw,kind,header,rows


def exact_plan(root,inventory):
    p,m,roster,_,_=discovery.open_inventory(root,inventory)
    assets={r["asset_id"]:r for r in sv.rows(p,"product_inventory")}
    coverage={r["scene_id"]:r for r in sv.rows(p,"source_coverage") if r["kind"]=="AUX_POEORB"}
    eligible=defaultdict(set)
    for link in sv.rows(p,"product_links"):
        if link["kind"]=="AUX_POEORB" and link["status"]=="orbit_validity_candidate":
            eligible[link["scene_id"]].add(link["asset_id"])
    links={}
    for r in roster:
        sid=r["scene_id"]
        require(sid in coverage,"Missing orbit coverage row")
        if coverage[sid]["status"]=="single_nomination":
            require(len(eligible[sid])==1,"Ambiguous orbit nomination")
            links[sid]=next(iter(eligible[sid]))
    selected=[]
    seen=set()
    for n in sv.rows(p,"acquisition_nominations"):
        if n["kind"]!="AUX_POEORB":continue
        a=assets[n["asset_id"]]
        require(a["kind"]=="AUX_POEORB" and a["status"]=="catalogue_candidate" and a["online"] is True
                and all(n[k]==a[k] for k in ("asset_id","name","uuid","catalogue_bytes"))
                and type(a["catalogue_bytes"]) is int and 0<a["catalogue_bytes"]<=MAX_PAYLOAD
                and inv.ORBIT.fullmatch(a["name"]) and a["name"].endswith((".EOF",".EOF.zip")) and str(UUID(a["uuid"]))==a["uuid"]
                and n["linked_products"]==sum(x==a["asset_id"] for x in links.values()),"Invalid orbit nomination")
        require(a["uuid"] not in seen,"Duplicate orbit UUID");seen.add(a["uuid"]);selected.append(a)
    require(set(links.values())=={a["asset_id"] for a in selected},"Orbit nomination roster differs from links")
    return p,m,roster,sorted(selected,key=lambda a:a["asset_id"]),links


def live_record(a,fetcher):
    query=inv.make_query("orbit_exact",a["platform"],a["name"],
        "Collection/Name eq 'SENTINEL-1' and Name eq '"+a["name"]+"'",[])
    r=inv.lookup(query,fetcher)
    rows=[e for p in r["pages"] for e in p["entries"]]
    require(r["status"]=="complete" and len(rows)==1,"Live exact orbit catalogue unavailable or ambiguous")
    e=rows[0]
    require(e["name"]==a["name"] and e["uuid"]==a["uuid"] and e["online"] is True
        and e["catalogue_bytes"]==a["catalogue_bytes"],"Live orbit catalogue identity, size or access differs")
    prior=json.loads(a["checksums_json"])
    # Never accept an affirmative conflict for the same named catalogue
    # representation. A provider omitting a checksum on a later response
    # does not erase the original metadata evidence.
    old_by_alg={c["algorithm"]:c["value"] for c in prior}
    require(all(c["algorithm"] not in old_by_alg or old_by_alg[c["algorithm"]]==c["value"] for c in e["checksums"]),
        "Live catalogue checksum differs from nominated identity")
    return r,e


def audit_payload(folder,a,archive,record,state):
    raw,kind,header,rows=read_payload(archive,a["name"])
    checks={ (c["algorithm"],c["value"]):c for c in json.loads(a["checksums_json"])+record["checksums"] }
    sha,compared=acquisition.archive_hashes(archive,[checks[k] for k in sorted(checks)])
    require(sha==state["sha256"] and archive.stat().st_size==state["bytes"]==state["total"],"POEORB bytes differ from transfer checkpoint")
    for c in compared:
        c["actual_eof_digest"]=hashlib.new(c["algorithm"],raw).hexdigest()
        if c["actual_eof_digest"]==c["value"]:
            c["status"]="matches_eof_member"
    status=("provider_checksum_not_supplied" if not compared else
        "provider_checksum_matched" if all(c["status"] in ("matches_eof_member","matches_downloaded_bytes") for c in compared)
        else "provider_checksum_review")
    return dict(archive_bytes=state["bytes"],archive_sha256=sha,eof_sha256=hashlib.sha256(raw).hexdigest(),
        representation=kind,provider_checksum_status=status,provider_checksum_comparison=compared,
        **header),rows


def verify(folder,a,parent,*,staged=False):
    acq.check_plain(folder)
    rp=folder/"receipt.json";sp=folder/"transfer.json";archive=folder/"payload.bin"
    if staged and not archive.exists():archive=folder/"payload.bin.part"
    for f in (rp,sp,archive):check_file(f)
    require({x.name for x in folder.iterdir()}=={rp.name,sp.name,archive.name},"Unexpected orbit receipt directory entries")
    r,state=read_json(rp),read_json(sp)
    require(r["schema"]==RECEIPT and r["asset_id"]==a["asset_id"] and r["uuid"]==a["uuid"] and r["name"]==a["name"] and r["inventory"]==parent
        and r["receipt_sha256"]==digest({k:v for k,v in r.items() if k!="receipt_sha256"}),"Orbit receipt identity differs")
    require(state["schema"]==acquisition.PART_SCHEMA and state["complete"] is True and state["scene_id"]==a["name"]
        and state["uuid"]==a["uuid"] and digest(state)==r["transfer_sha256"],"Orbit transfer state differs")
    live=r["live_record"]
    evidence=r["live_evidence"]
    require(evidence["status"]=="complete" and [e for page in evidence["pages"] for e in page["entries"]]==[live],
        "Orbit live catalogue evidence differs")
    require(live["uuid"]==a["uuid"] and live["name"]==a["name"] and live["catalogue_bytes"]==a["catalogue_bytes"] and live["online"] is True,"Orbit catalogue receipt differs")
    actual,rows=audit_payload(folder,a,archive,live,state)
    require(actual==r["payload"],"Orbit EOF audit differs")
    return r,rows


def acquire_one(root,a,parent,budget,tokens,*,fetcher=cdse.fetch_catalogue,opener=cdse.open_download,restart_partial=False):
    p=OrbitProduct(a["name"],a["uuid"],a["catalogue_bytes"])
    with acquisition.product_lock(root,p):
        base=directory(root,"downloads","sentinel1","enrichment","poeorb",create=True)
        final=base/p.uuid;partial=base/(".partial-"+p.uuid)
        if final.exists() or final.is_symlink():return verify(final,a,parent)
        if partial.exists() or partial.is_symlink():
            acq.check_plain(partial);require(partial.is_dir(),"Invalid staged orbit directory")
            if (partial/"receipt.json").exists():
                r,rows=verify(partial,a,parent,staged=True)
                if (partial/"payload.bin.part").exists():(partial/"payload.bin.part").rename(partial/"payload.bin")
                acq.publish_directory(partial,final);return r,rows
            if restart_partial:partial.rename(base/(".abandoned-"+p.uuid+"-"+uuid4().hex))
        partial.mkdir(exist_ok=True)
        part=partial/"payload.bin.part";state_path=partial/"transfer.json"
        require({f.name for f in partial.iterdir()}<={part.name,state_path.name},"Unexpected staged orbit files")
        evidence,live=live_record(a,fetcher)
        # Enforce a small per-product limit in addition to the invocation-wide budget.
        class Limited:
            def __init__(self):self.start=budget.used
            @property
            def remaining(self):return min(budget.remaining,MAX_PAYLOAD-(budget.used-self.start))
            def admit(self,n):require(n<=self.remaining,"Orbit transfer exceeds per-product or total byte budget")
            def consume(self,n):self.admit(n);budget.consume(n)
        limited=Limited()
        initial=acquisition.part_state(part,state_path,p)
        if initial:
            # The retained prefix must also count against the per-product bound.
            limited.start-=initial["bytes"]
        state=acquisition.transfer(part,state_path,p,tokens,limited,opener=opener,reserve_bytes=RESERVE,show_progress=False)
        payload,rows=audit_payload(partial,a,part,live,state)
        r=dict(schema=RECEIPT,asset_id=a["asset_id"],name=a["name"],uuid=a["uuid"],inventory=parent,
               acquired_utc=cdse.now(),live_evidence=evidence,live_record=live,transfer_sha256=digest(state),payload=payload)
        r["receipt_sha256"]=digest(r)
        acquisition.atomic_json(partial/"receipt.json",r)
        part.rename(partial/"payload.bin")
        acq.publish_directory(partial,final)
        return r,rows


class Orbit:
    """Nominal Earth-fixed OSVs with strictly bounded hermite interpolation."""
    def __init__(self,header,rows):
        self.start=inv.utc(header["validity_start_utc"]);self.stop=inv.utc(header["validity_stop_utc"])
        self.rows=rows;self.times=[inv.utc(r["time_utc"]) for r in rows]
        self.position=np.array([[r[k] for k in ("x_m","y_m","z_m")] for r in rows],dtype=float)
        self.velocity=np.array([[r[k] for k in ("vx_m_s","vy_m_s","vz_m_s")] for r in rows],dtype=float)
    def coverage(self,start,stop):
        left=bisect_left(self.times,start);right=bisect_left(self.times,stop)
        if left<len(self.times) and self.times[left]!=start:left-=1
        if start<self.start or stop>self.stop or left<0 or right>=len(self.times):
            return "outside_eof_support",None,None,None
        gap=max(((self.times[i+1]-self.times[i]).total_seconds() for i in range(left,right)),default=0.)
        if any(r["quality"]!="NOMINAL" for r in self.rows[left:right+1]):status="non_nominal_osv_review"
        elif gap>MAX_GAP:status="osv_gap_review"
        else:status="nominal_bracketed"
        return status,inv.iso(self.times[left]),inv.iso(self.times[right]),gap
    def evaluate(self,t):
        status,_,_,_=self.coverage(t,t)
        if status!="nominal_bracketed":return None
        j=bisect_left(self.times,t)
        if self.times[j]==t:return self.position[j].copy(),self.velocity[j].copy()
        i=j-1
        return hermite(self.position[i],self.velocity[i],self.position[j],self.velocity[j],
            (self.times[j]-self.times[i]).total_seconds(),(t-self.times[i]).total_seconds())


def hermite(p0,v0,p1,v1,dt,elapsed):
    """Cubic Hermite position and analytic velocity, with no extrapolation."""
    require(0<dt and 0<=elapsed<=dt,"Invalid Hermite support")
    u=elapsed/dt
    p=(2*u**3-3*u**2+1)*p0+(u**3-2*u**2+u)*dt*v0+(-2*u**3+3*u**2)*p1+(u**3-u**2)*dt*v1
    v=(6*u**2-6*u)/dt*p0+(3*u**2-4*u+1)*v0+(-6*u**2+6*u)/dt*p1+(3*u**2-2*u)*v1
    return p,v


def asset_row(a,status,r=None,failure_type=None):
    return dict(asset_id=a["asset_id"],name=a["name"],uuid=a["uuid"],status=status,failure_type=failure_type,catalogue_bytes=a["catalogue_bytes"],
        **({**{k:r["payload"].get(k) for k in
                ("archive_bytes","archive_sha256","eof_sha256","representation","provider_checksum_status","validity_start_utc","validity_stop_utc","frame","time_reference","osv_count","nominal_osvs","max_gap_s")},
             "receipt_sha256":r["receipt_sha256"],"receipt_path":f"downloads/sentinel1/enrichment/poeorb/{a['uuid']}/receipt.json"} if r else
           {k:None for k in ("archive_bytes","archive_sha256","eof_sha256","receipt_sha256","receipt_path","representation","provider_checksum_status","validity_start_utc","validity_stop_utc","frame","time_reference","osv_count","nominal_osvs","max_gap_s")}))


@counted_operation
def run(root,inventory,*,mode="preview",max_download_bytes=None,prompt_auth=False,restart_partial=False,
        fetcher=cdse.fetch_catalogue,opener=cdse.open_download,tokens=None):
    root=acq.filesystem_root(Path(root))
    p,_,roster,assets,links=exact_plan(root,inventory)
    parent=ov.ref(root,p)
    summary=dict(source_products=len(roster),nominated_source_products=len(links),nominated_orbits=len(assets),
        nominated_catalogue_bytes=sum(a["catalogue_bytes"] for a in assets))
    require(mode in ("preview","download","offline"),"Unknown orbit mode")
    if mode=="preview":return None,dict(summary,downloaded_bytes=0)
    if mode=="download":
        require(type(max_download_bytes) is int and 0<max_download_bytes<=MAX_STANDING_BUDGET,"Positive byte budget at most 100 GB required")
        budget=acquisition.Budget(max_download_bytes);tokens=tokens or cdse.Tokens(prompt=prompt_auth)
    else:
        require(max_download_bytes is None and not prompt_auth and not restart_partial,"Offline verification does not accept transfer flags")
        budget=None
    tables={k:[] for k in SPECS};orbits={};byasset={}
    base=directory(root,"downloads","sentinel1","enrichment","poeorb")
    for a in progress(assets,total=len(assets),desc="Precise orbit payloads"):
        dest=base/a["uuid"]
        try:
            if dest.exists() or dest.is_symlink():r,rows=verify(dest,a,parent)
            elif mode=="download":r,rows=acquire_one(root,a,parent,budget,tokens,fetcher=fetcher,opener=opener,restart_partial=restart_partial)
            else:
                tables["orbit_assets"].append(asset_row(a,"not_retained"));continue
            status="provider_checksum_review" if r["payload"]["provider_checksum_status"]=="provider_checksum_review" else "locally_verified_eof"
            row=asset_row(a,status,r);tables["orbit_assets"].append(row)
            if status=="locally_verified_eof":orbits[a["asset_id"]]=Orbit(r["payload"],rows)
            tables["orbit_vectors"].extend(dict(x,asset_id=a["asset_id"],eof_sha256=r["payload"]["eof_sha256"]) for x in rows)
        except cdse.AuthenticationError:
            tables["orbit_assets"].append(asset_row(a,"authentication_failed"));break
        except (cdse.ServiceError,ValueError,TypeError,OverflowError,OSError,KeyError,zipfile.BadZipFile) as exc:
            # Preserve failed bytes/receipt; keep diagnostic output free of paths, raw responses and secrets.
            tables["orbit_assets"].append(asset_row(a,"payload_or_verification_review",failure_type=type(exc).__name__))
    byasset={r["asset_id"]:r for r in tables["orbit_assets"]}
    for a in assets:
        if a["asset_id"] not in byasset:tables["orbit_assets"].append(asset_row(a,"deferred_authentication"))
    byasset={r["asset_id"]:r for r in tables["orbit_assets"]}
    for s in roster:
        aid=links.get(s["scene_id"]);start,stop=inv.utc(s["start_utc"]),inv.utc(s["stop_utc"])
        lo,hi=start-inv.ORBIT_MARGIN,stop+inv.ORBIT_MARGIN
        status,left,right,gap=orbits[aid].coverage(lo,hi) if aid in orbits else (byasset[aid]["status"] if aid else "no_unique_nomination",None,None,None)
        tables["source_orbits"].append(dict(scene_id=s["scene_id"],asset_id=aid,status=status,source_start_utc=inv.iso(start),source_stop_utc=inv.iso(stop),
            required_start_utc=inv.iso(lo),required_stop_utc=inv.iso(hi),left_osv_utc=left,right_osv_utc=right,bracket_max_gap_s=gap))
    summary.update(orbit_status=dict(Counter(r["status"] for r in tables["orbit_assets"])),
        source_coverage=dict(Counter(r["status"] for r in tables["source_orbits"])),osv_count=len(tables["orbit_vectors"]),
        retained_archive_bytes=sum(r["archive_bytes"] or 0 for r in tables["orbit_assets"]),promoted_labels=0,verified_registrations=0)
    path,_=snapshots.publish(root,FAMILY,SCHEMA,dict(inventory=parent,policy=POLICY),SPECS,tables,summary,csv_tables=("orbit_assets","source_orbits"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Orbit component deterministic readback differs")
    return path,dict(summary,downloaded_bytes=budget.used if budget else 0)
