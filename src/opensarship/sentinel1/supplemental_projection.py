"""Candidate geographic center correspondence to independent same-take products.

An inverse SAFE grid is a search prior, not an observed image match, vessel
location, or evidence of absolute geolocation accuracy. Preserve every valid
burst/swath hypothesis and every reviewed source or unavailable target.
"""
from collections import Counter, defaultdict
from pathlib import Path

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..ossdd.acquisition import directory
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, geolocation as geo, inverse_grid as ig, metadata, slc_geometry as sg, snapshots, spatial_vtor as sv, supplemental

SCHEMA="opensarship-sentinel1-supplemental-projection-v1"
FAMILY=("enhancements","sentinel1","supplemental_projection")
POLICY="Exact source band transforms only; independent same-polarization chip-center geographic priors; bounded inverse GRD grid or SLC time grid and burst-valid samples; retain alternatives; no pixel match, identity or label acceptance."
BASE="search_id:s source_transform_id:s source_measurement_id:s source_measurement_sha256:s source_scene_id:s source_raster_id:s source_chip_sha256:s source_x:f source_y:f dataset:s observation_id:s patch_id:s polarization:s source_latitude:f source_longitude:f target_scene_id:s target_product_type:s"
SPECS={
    "searches":BASE+" target_measurements:i usable_measurements:i valid_priors:i review_priors:i status:s",
    "priors":BASE+" prior_id:s target_measurement_id:s target_measurement_path:s target_measurement_sha256:s target_annotation_sha256:s target_swath:s target_x:f target_y:f burst_index:i azimuth_time_utc:s numerical_roundtrip_m:f status:s",
    "measurement_geometry":"scene_id:s measurement_path:s measurement_sha256:s annotation_sha256:s polarization:s swath:s status:s usable_cells:i skipped_cells:i",
    "product_quality":"scene_id:s product_type:s metadata_status:s searches:i valid_searches:i ambiguous_searches:i valid_priors:i source_observations:i source_patches:i projected_observations:i projected_patches:i",
}


def models(measures,points,bursts,product_types):
    """Build once per measurement; verify every underlying XML provenance."""
    g=defaultdict(list);b=defaultdict(list)
    for r in points:g[sv.key(r)].append(r)
    for r in bursts:b[sv.key(r)].append(r)
    grd=geo.grids_for({sv.key(m):m for m in measures if product_types[m["scene_id"]]=="GRD"},points)
    result={};quality=[]
    for m in measures:
        key=sv.key(m)
        row={k:m[k] for k in ("scene_id","measurement_path","measurement_sha256","annotation_sha256","polarization","swath")}
        try:
            require(m["status"]=="metadata_parsed","Reviewed measurement")
            if product_types[m["scene_id"]]=="GRD":
                inverse=ig.PixelInverse(grd[key]);burst=None
            else:
                burst=sg.BurstGeometry(m,b[key]);inverse=ig.TimeInverse(sg.TimeGrid(m,g[key]))
            require(bool(inverse.cells),"No invertible geographic cells")
            result[key]=(inverse,burst)
            row.update(status="geometry_candidate",usable_cells=len(inverse.cells),skipped_cells=inverse.skipped_cells)
        except (ValueError,KeyError,TypeError,OverflowError):
            row.update(status="geometry_review",usable_cells=0)
        quality.append(row)
    return result,quality


def project(target,product,transforms,centers,measures,geometry):
    """Yield one search per source transform and every numerical hypothesis."""
    same_pol=defaultdict(list)
    for m in measures:same_pol[m["polarization"]].append(m)
    for t in transforms:
        p=centers.get(t["transform_id"])
        base=dict(source_transform_id=t["transform_id"],source_measurement_id=t["measurement_id"],
            source_measurement_sha256=t["measurement_sha256"],source_scene_id=t["scene_id"],source_raster_id=t["raster_id"],
            source_chip_sha256=t.get("chip_sha256"),source_x=p.get("source_x") if p else None,source_y=p.get("source_y") if p else None,
            dataset=t["dataset"],observation_id=t["observation_id"],patch_id=t["patch_id"],polarization=t["polarization"],
            source_latitude=p["latitude"] if p else None,source_longitude=p["longitude"] if p else None,
            target_scene_id=target["scene_id"],target_product_type=target["product_type"])
        base["search_id"]=digest([t["transform_id"],target["scene_id"]])
        candidates=same_pol[t["polarization"]]
        usable=[m for m in candidates if sv.key(m) in geometry]
        search=dict(base,target_measurements=len(candidates),usable_measurements=len(usable),valid_priors=0,review_priors=0)
        priors=[]
        exact=t["exact_complex"] is True if t["product_type"]=="SLC" else t["exact_pixel_fraction"]==1
        if not exact:status="source_transform_not_exact"
        elif not p or p["status"] not in sv.GEO_OK:status="source_center_review"
        elif not product.get("archive_sha256"):status="target_archive_unverified"
        elif not candidates:status="target_polarization_missing" if measures and product.get("status")=="metadata_parsed" else "target_metadata_unavailable"
        elif not usable:status="target_geometry_review"
        else:
            for m in usable:
                inverse,burst=geometry[sv.key(m)]
                args=(p["latitude"],p["longitude"])
                q=ig.burst_priors(burst,inverse,*args) if burst else inverse.locate(*args)
                for r in q:
                    mid=sv.measurement_id(m);x,y=r["source_x"],r["source_y"]
                    priors.append(dict(base,prior_id=digest([base["search_id"],mid,x,y,r.get("burst_index")]),
                        target_measurement_id=mid,target_measurement_path=m["measurement_path"],target_measurement_sha256=m["measurement_sha256"],
                        target_annotation_sha256=m["annotation_sha256"],target_swath=m["swath"],target_x=x,target_y=y,
                        burst_index=r.get("burst_index"),azimuth_time_utc=sg.iso(r["azimuth_time_s"]) if burst else None,
                        numerical_roundtrip_m=r["roundtrip_residual_m"],status=r["status"]))
            n=sum(r["status"]=="geographic_prior_candidate" for r in priors)
            search.update(valid_priors=n,review_priors=len(priors)-n)
            status=("multiple_geographic_priors" if n>1 else "geographic_prior_candidate" if n else
                    "target_sample_review" if priors else "outside_invertible_grid_support")
            # An unavailable same-band swath prevents asserting a unique search location.
            if len(usable)<len(candidates) or product.get("status")=="partial_metadata":status="partial_target_geometry_review"
        yield dict(search,status=status),priors


@counted_operation
def run(root,plan_path,metadata_path):
    root=acq.filesystem_root(Path(root));plan=supplemental.open_plan(root,plan_path)
    plan_identity=read_json(plan["path"]/"manifest.json")["identity"]
    graph=sv.Component(root,plan_identity["spatial_vtor"]["path"])
    require(graph.ref==plan_identity["spatial_vtor"],"Spatial VTOR parent differs")
    mp=acq.filesystem_path(root/Path(metadata_path))
    require(mp.parent==directory(root,*metadata.SUPPLEMENTAL_FAMILY),"Use exact supplemental metadata component")
    manifest=bulk._plain_manifest(mp,metadata.SUPPLEMENTAL_SCHEMA);parents=manifest["identity"]["parents"]
    require(parents["supplemental_plan"]==bulk._plan_ref(root,plan) and parents["policy"]==metadata.POLICY,"Supplemental metadata parent differs")
    scope=parents["scope"];require(scope in ("all","GRD","SLC"),"Invalid supplemental metadata scope")
    selected=[r for r in plan["rows"] if scope=="all" or r["product_type"]==scope]
    types={r["scene_id"]:r["product_type"] for r in selected}
    products=sv.index(sv.rows(mp,"products"),lambda r:r["scene_id"])
    require(set(products)==set(types),"Supplemental metadata product scope differs")
    measures=sv.rows(mp,"measurements")
    require(all(m["scene_id"] in types and products[m["scene_id"]]["uuid"]==m["uuid"] for m in measures),"Supplemental measurement product lineage differs")
    sv.index(measures,sv.key)
    geometry,quality=models(measures,sv.rows(mp,"geolocation_points"),sv.rows(mp,"bursts"),types)
    by_scene=defaultdict(list);mt=defaultdict(list)
    ts=graph.read("transforms").to_pylist()
    for t in ts:by_scene[t["scene_id"]].append(t)
    for m in measures:mt[m["scene_id"]].append(m)
    centers=sv.index(graph.read("coordinates",filters=[("point_kind","=","chip_center")]).to_pylist(),lambda r:r["transform_id"])
    tables=dict(searches=[],priors=[],measurement_geometry=quality,product_quality=[])
    for target in progress(selected,desc="Project supplemental product centers",report_each=True):
        sid=target["scene_id"]
        transforms=[t for scene in target["linked_canonical_scenes"] for t in by_scene[scene]]
        searches=[];priors=[]
        for search,qs in project(target,products[sid],transforms,centers,mt[sid],geometry):
            searches.append(search);priors.extend(qs)
        valid=[r for r in searches if r["valid_priors"]]
        def count(rows,key):return len({r[key] for r in rows if r[key] is not None})
        tables["product_quality"].append(dict(scene_id=sid,product_type=types[sid],metadata_status=products[sid]["status"],
            searches=len(searches),valid_searches=len(valid),ambiguous_searches=sum(r["valid_priors"]>1 for r in searches),
            valid_priors=sum(r["valid_priors"] for r in searches),source_observations=count(searches,"observation_id"),
            source_patches=count(searches,"patch_id"),projected_observations=count(valid,"observation_id"),projected_patches=count(valid,"patch_id")))
        tables["searches"].extend(searches);tables["priors"].extend(priors)
    searches=tables["searches"];valid=[r for r in searches if r["valid_priors"]]
    summary=dict(selected_products=len(selected),products_with_verified_metadata_source=sum(bool(p["archive_sha256"]) for p in products.values()),
        target_measurements=len(measures),usable_target_measurements=len(geometry),source_band_searches=len(searches),
        source_band_searches_with_valid_priors=len(valid),multiple_prior_searches=sum(r["valid_priors"]>1 for r in searches),
        valid_geographic_priors=sum(r["valid_priors"] for r in searches),review_priors=sum(r["review_priors"] for r in searches),
        projected_distinct_observations=len({r["observation_id"] for r in valid if r["observation_id"] is not None}),
        projected_distinct_ossdd_patches=len({r["patch_id"] for r in valid if r["patch_id"] is not None}),
        archive_payload_bytes=0,verified_registrations=0,labels_transferred=0,accepted_vessel_associations=0)
    summary.update({"search_"+k:n for k,n in sorted(Counter(r["status"] for r in searches).items())})
    return snapshots.publish(root,FAMILY,SCHEMA,dict(supplemental_plan=bulk._plan_ref(root,plan),metadata=ov.ref(root,mp),
        spatial_vtor=graph.ref,scope=scope,policy=POLICY),SPECS,tables,summary,csv_tables=("product_quality","measurement_geometry"))
