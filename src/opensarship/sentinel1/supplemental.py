"""Explicitly separate, high-priority same-take Level-1 nomination and acquisition.

A plan uses only pinned sibling catalogue evidence and an independent spatial
VTOR snapshot. It is not an authorization to download or transfer labels.
"""
from pathlib import Path
import tempfile

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..split_exports import digest, read_json, require, write_json, verify_manifest
from ..products import POLARIZATION_MAP
from . import bulk, geolocation as geo, siblings, spatial_vtor

SCHEMA=bulk.SUPPLEMENTAL_PLAN_SCHEMA
POLICY="Eligible high-priority noncanonical complementary Level-1 siblings only; exact full name/UUID; separate archive storage; explicit transfer authorization; no inherited labels."


def derive(plan,groups):
    """Recompute high-priority candidates from pinned group query evidence."""
    require(all(g["status"]=="complete" for g in groups),"Incomplete same-take catalogue groups")
    rel=siblings.propose(plan,groups)
    high=[r for r in rel["candidates"] if r["priority"]=="high" and r["status"]=="eligible" and not r["canonical_member"]]
    canonical={r["scene_id"] for r in plan["rows"]}
    uuids={r["record"]["id"] for r in plan["records"] if r["status"]=="eligible"}
    by_name={r["scene_id"]:r for g in groups for r in g["records"]}
    records=[];rows=[]
    links={}
    for l in rel["candidate_links"]:
        if l["relation"]=="complementary_level1_high_overlap" and l["catalogue_envelope_overlap"] is not False:
            links.setdefault(l["scene_id"],[]).append(l["canonical_scene_id"])
    for c in sorted(high,key=lambda r:(r["product_type"]!="GRD",r["scene_id"])):
        sid=c["scene_id"];m=siblings.fields(sid);r=by_name[sid]
        require(sid not in canonical and c["uuid"] not in uuids and r["record"]["id"]==c["uuid"] and c["catalogue_bytes"]==r["record"]["content_length"],"Supplemental product collides with canonical roster")
        require(c["product_type"] in ("GRD","SLC") and links.get(sid),"Supplemental product lacks complementary canonical link")
        rows.append(dict(scene_id=sid,product_type=c["product_type"],mode=m["acquisition_mode"],polarizations=list(POLARIZATION_MAP[m["polarization_code"]]),
            group_key=c["group_key"],linked_canonical_scenes=sorted(set(links[sid])),canonical_observations=0,datasets=[],label_transfer_status="unverified"))
        records.append(r)
    require(len(rows)==len({r["scene_id"] for r in rows})==len({r["record"]["id"] for r in records}),"Duplicate supplemental product")
    before=digest(records);bulk._validate_catalogue_rows(rows,records);require(digest(records)==before,"Supplemental catalogue collision")
    return rows,records


def inputs(root,plan,sibling_path,spatial_path):
    p,m,sref=geo.component(root,sibling_path,"siblings",(siblings.SCHEMA,),plan)
    groups=read_json(p/"catalogue_groups.json")
    require(digest(groups)==m["identity"]["parents"]["query_evidence_sha256"],"Sibling catalogue group evidence differs")
    st=ov.owned(root,spatial_path,spatial_vtor.FAMILY,direct=True)
    sm=bulk._plain_manifest(st,spatial_vtor.SCHEMA);vref=ov.ref(root,st)
    require(sm["identity"]["parents"]["plan"]==bulk._plan_ref(root,plan),"Spatial VTOR plan differs")
    s=read_json(st/"summary.json")
    require(s["canonical_products"]==len(plan["rows"]) and s["verified_registrations"]==s["labels_transferred"]==s["accepted_vessel_associations"]==0,"Spatial VTOR summary differs")
    require(s["grd_native_transform_rasters"]>0 and s["slc_native_transform_rasters"]>0 and s["grd_ossdd_transform_patches"]>0,"Complete provisional spatial registration before supplemental nomination")
    rows,records=derive(plan,groups)
    return rows,records,sref,vref


def prepare(root,canonical_plan,sibling_path,spatial_path):
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,canonical_plan)
    rows,records,sref,vref=inputs(root,plan,sibling_path,spatial_path)
    ident=dict(schema=SCHEMA,canonical_plan=bulk._plan_ref(root,plan),siblings=sref,spatial_vtor=vref,policy=POLICY,
        roster_sha256=digest(rows),catalogue_sha256=digest(records))
    family=bulk._plan_family(root,True,supplemental=True);dest=family/digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=family,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name;stage.mkdir()
            write_json(stage/"roster.json",rows);write_json(stage/"catalogue.json",records)
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=stage.name,
                files={p.name:acq.hash_file(p) for p in stage.iterdir()}))
            verify_manifest(stage,SCHEMA);acq.publish_directory(stage,dest)
    return dest,open_plan(root,dest)


def open_plan(root,path):
    root=acq.filesystem_root(Path(root));path=acq.filesystem_path(root/Path(path))
    require(path.parent==bulk._plan_family(root,supplemental=True),"Use exact supplemental plan directory")
    m=bulk._plain_manifest(path,SCHEMA);i=m["identity"]
    require(set(m["files"])=={"roster.json","catalogue.json"} and i["policy"]==POLICY,"Unexpected supplemental plan inventory/policy")
    p=bulk.open_plan(root,i["canonical_plan"]["path"]);require(bulk._plan_ref(root,p)==i["canonical_plan"],"Canonical plan changed")
    rows,records,sref,vref=inputs(root,p,i["siblings"]["path"],i["spatial_vtor"]["path"])
    require(sref==i["siblings"] and vref==i["spatial_vtor"] and rows==read_json(path/"roster.json") and records==read_json(path/"catalogue.json") and
        digest(rows)==i["roster_sha256"] and digest(records)==i["catalogue_sha256"],"Supplemental candidate plan differs")
    return dict(rows=rows,records=records,path=path,plan_sha256=acq.hash_file(path/"manifest.json"))


def summary(plan):
    sizes={k:sum(c["record"]["content_length"] for r,c in zip(plan["rows"],plan["records"]) if r["product_type"]==k) for k in ("GRD","SLC")}
    return dict(supplemental_products=len(plan["rows"]),grd_products=sum(r["product_type"]=="GRD" for r in plan["rows"]),
        slc_products=sum(r["product_type"]=="SLC" for r in plan["rows"]),catalogue_bytes=sum(sizes.values()),
        catalogue_grd_bytes=sizes["GRD"],catalogue_slc_bytes=sizes["SLC"],verified_label_transfers=0)
