"""Re-run only incomplete take discovery with independent family scopes.

The original immutable v1 inventory is verified and its orbit evidence reused.
A known COG representation is not a new native resolution. Unknown names are
still review cases, never silently classified as absent.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, cdse, enrichment_inventory as inv, snapshots, spatial_vtor as sv

SCHEMA="opensarship-sentinel1-enrichment-family-discovery-v1"
FAMILY=("enhancements","sentinel1","enrichment_family_discovery")
POLICY="Independent OCN, ETAD, alternate native GRD scopes; verified v1 orbit evidence reuse; known COG representations excluded; no payload or promotion."
SPECS=dict(inv.SPECS, row_diagnostics="inventory_version:s query_id:s scope:s query_kind:s name:s uuid:s disposition:s")


def open_inventory(root,path):
    """Open and deterministically replay the exact original v1 inventory."""
    path=ov.owned(root,path,inv.FAMILY,direct=True)
    manifest=bulk._plain_manifest(path,inv.SCHEMA)
    parents=manifest["identity"]["parents"]
    review=parents["review"]["path"]
    inv.run(root,review,mode="replay",replay=path)
    return path,manifest,sv.rows(path,"source_products"),read_json(path/"query_specs.json"),read_json(path/"catalogue_evidence.json")


def targeted_specs(roster,old_specs):
    byid={r["scene_id"]:r for r in roster}
    output=[]
    for s in old_specs:
        if s["kind"]=="orbit":
            output.append(s)
            continue
        require(s["kind"]=="take","Unexpected v1 query type")
        sat,mode,_,_=s["scope"].split(":")
        prefix=sat+"_"+mode+"_"
        codes={byid[x]["product_code"] for x in s["scene_ids"] if byid[x]["product_type"]=="GRD"}
        # In single-resolution groups the previous native class is not queried.
        # Multiple existing classes may still offer a complementary class to
        # individual sources, so keep all three in that case.
        alt=[k for k in ("GRDH","GRDM","GRDF") if codes!={k}]
        filters={"OCN":f"startswith(Name,'{prefix}OCN_')",
                 "ETAD":f"startswith(Name,'{prefix}ETA_')",
                 "alternate_GRD":"("+" or ".join(f"startswith(Name,'{prefix}{k}_')" for k in alt)+")"}
        for kind,clause in filters.items():
            output.append(inv.make_query(kind,sat,s["scope"],s["clause"]+" and "+clause,s["scene_ids"]))
    return output


def row_diagnostics(specs,results,version):
    out=[]
    for s,r in zip(specs,results):
        if s["kind"]=="orbit":continue
        for p in r["pages"]:
            for e in p["entries"]:
                try:a=inv.normalized(e)
                except (ValueError,TypeError,OverflowError):a=None
                disposition=("known_cog_representation" if inv.cog_variant(e["name"]) else
                    "normalized_"+a["kind"] if a else
                    "unrecognized_target_family" if any(k in e["name"] for k in ("_GRD","_OCN_","_ETA_")) else
                    "other_catalogue_family")
                out.append(dict(inventory_version=version,query_id=s["query_id"],scope=s["scope"],
                    query_kind=s["kind"],name=e["name"],uuid=e["uuid"],disposition=disposition))
    return out


@counted_operation
def run(root,inventory,*,lookup=False,replay=None,workers=4,fetcher=cdse.fetch_catalogue):
    # Match ov.owned() and the other Sentinel-1 workflows: on Windows
    # these paths use the extended-length namespace, including lineage refs.
    root=acq.filesystem_root(Path(root))
    path,manifest,roster,old_specs,old_results=open_inventory(root,inventory)
    specs=targeted_specs(roster,old_specs)
    prior={r["query_id"]:r for r in old_results}
    pending=[s for s in specs if s["kind"]!="orbit" or prior[s["query_id"]]["status"]!="complete"]
    parents=dict(inventory=ov.ref(root,path),policy=POLICY,query_specs_sha256=digest(specs))
    if not lookup and replay is None:
        return None,dict(source_products=len(roster),reused_orbit_queries=len(specs)-len(pending),
                         pending_queries=len(pending),query_types=dict(Counter(s["kind"] for s in pending)),downloaded_bytes=0)
    require(type(workers) is int and 1<=workers<=4,"Catalogue workers must be 1–4")
    if replay is not None:
        require(not lookup,"Choose lookup or replay")
        dest=ov.owned(root,replay,FAMILY,direct=True)
        m=bulk._plain_manifest(dest,SCHEMA)
        require(m["identity"]["parents"]==parents and read_json(dest/"query_specs.json")==specs,"Family discovery replay lineage differs")
        results=read_json(dest/"catalogue_evidence.json")
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fresh=list(progress(pool.map(lambda s:inv.lookup(s,fetcher),pending),total=len(pending),desc="Family catalogue",quiet=True))
        byid={**prior,**{r["query_id"]:r for r in fresh}}
        results=[byid[s["query_id"]] for s in specs]
    tables,summary=inv.build(roster,specs,results)
    tables["row_diagnostics"]=row_diagnostics(old_specs,old_results,"v1")+row_diagnostics(specs,results,"family")
    summary.update(reused_orbit_queries=len(specs)-len(pending),fresh_query_scopes=len(pending),
        legacy_row_dispositions=dict(Counter(r["disposition"] for r in tables["row_diagnostics"] if r["inventory_version"]=="v1")),
        family_row_dispositions=dict(Counter(r["disposition"] for r in tables["row_diagnostics"] if r["inventory_version"]=="family")))
    extras={"query_specs.json":specs,"catalogue_evidence.json":results}
    if replay is None:
        dest,_=snapshots.publish(root,FAMILY,SCHEMA,parents,SPECS,tables,summary,extras=extras,csv_tables=tuple(SPECS))
    else:
        require(m["identity"]["extras"]=={k:digest(v) for k,v in extras.items()},"Family discovery evidence differs")
    require(all(sv.rows(dest,k)==v for k,v in tables.items()) and read_json(dest/"summary.json")==summary,"Family discovery readback differs")
    return dest,summary
