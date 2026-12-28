"""Separate OSSDD header transforms, product hypotheses and catalogue evidence.

Neither a short product UID, a valid header affine, nor an exact catalogue
lookup of a canonical candidate establishes the actual OSSDD source product,
chip-to-measurement grid, observation correspondence or physical vessel size.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree as ET

import pyarrow as pa
import pyarrow.parquet as pq

from .. import acquisition as acq, dataset_model, products, vtor_canonical
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, cdse, georeference as geo, vtor as ov

SCHEMA = "opensarship-ossdd-satellite-metadata-v1"
SNAPSHOT_SCHEMA = "opensarship-ossdd-cdse-snapshot-v1"
FAMILY = ov.FAMILY+("metadata",)
SNAPSHOT_FAMILY = ov.FAMILY+("cdse",)
CLAIM_FIELDS = frozenset({"product_id","source_product_id","scene_id","sentinel1_product","product_name","source_product_name"})
LOCAL_FIELDS = ("metadata_product_id","metadata_product_type","metadata_mission","metadata_acquisition_mode",
                "metadata_absolute_orbit","metadata_relative_orbit","metadata_pass","metadata_orbit_cycle",
                "metadata_data_take_id_int","metadata_processing_system","metadata_sample_type",
                "range_pixel_spacing_m","azimuth_pixel_spacing_m","metadata_raster_height_px",
                "metadata_raster_width_px","metadata_srgr_flag","metadata_incidence_near_deg",
                "metadata_incidence_far_deg","metadata_radar_frequency_mhz","metadata_prf_hz",
                "metadata_range_looks","metadata_azimuth_looks","metadata_first_line_utc",
                "metadata_last_line_utc","metadata_slant_range_first_pixel_m","metadata_line_time_interval_sec")
# Map only directly comparable, unit-independent catalogue attributes.
FIELD_MAP = {"metadata_absolute_orbit":"orbitNumber","metadata_relative_orbit":"relativeOrbitNumber",
             "metadata_pass":"orbitDirection"}
POLICY = dict(product="full identifier claims or suffix hypotheses, not accepted source identity",
              catalogue="explicit exact-name public CDSE lookup of hypotheses only; no nearby fallback",
              georeference=geo.POLICY, metric="no original measurement-grid inference or verified vessel labels")
S,I,F,B=pa.string(),pa.int64(),pa.float64(),pa.bool_()
LS,LF=pa.list_(S),pa.list_(F)
SPECS={
    "raster_transforms":pa.schema([
        ("raster_id",S),("patch_id",S),("file_id",S),("role",S),("width_px",I),("height_px",I),
        ("tag_ids",LS),("status",S),("reason",S),("crs_epsg",I),("model_units",S),("raster_type",S),
        ("transform_encoding",S),("affine_center",LF),("outer_corners_xy",LF),("center_x",F),("center_y",F),
        ("grid_step_x",F),("grid_step_y",F),("grid_area_per_pixel",F),("inverse_residual_px",F)]),
    "patch_metadata":pa.schema([
        ("patch_id",S),("patch_key",S),("source_split",S),("prefix",S),("source_product_status",S),
        ("candidate_scene_ids",LS),("explicit_product_claims",LS),("claim_evidence_json",S),
        ("header_transform_status",S),("paired_header_raster_id",S),
        ("resolved_source_product_id",S),("source_window_x_px",I),("source_window_y_px",I),
        ("native_measurement_transform_json",S)]),
    "product_candidates":pa.schema([
        ("patch_id",S),("scene_id",S),("basis",LS),("canonical_product_present",B)]),
    "products":pa.schema([
        ("scene_id",S),("canonical_product_present",B),("platform",S),("acquisition_mode",S),
        ("product_code",S),("polarization_code",S),("expected_polarizations",LS),("start_utc",S),
        ("stop_utc",S),("absolute_orbit",I),("data_take_id",S),("product_uid",S),
        ("canonical_metadata_json",S),("catalogue_status",S),("catalogue_time_status",S),("catalogue_identity_status",S),
        ("catalogue_evidence_json",S)]),
    "metadata_fields":pa.schema([
        ("scene_id",S),("field",S),("canonical_value_json",S),("canonical_status",S),
        ("catalogue_attribute",S),("catalogue_value_json",S),("comparison_status",S),
        ("missing_canonical_catalogue_candidate",B)]),
}


def js(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False)


def normalized_name(value):
    if not isinstance(value,str):
        return None
    v=value.strip().upper().removesuffix(".SAFE")
    match=products.SENTINEL1_PATTERN.fullmatch(v)
    if match and match["product_code"].startswith("GRD"):
        try:
            if stamp(match["start_time"])<=stamp(match["stop_time"]):
                return v
        except ValueError:
            pass
    return None


def header_claims(raster):
    raw=raster["geotiff_tags_json"]
    if raw is None:
        return []
    xml=json.loads(raw).get("42112")
    if not isinstance(xml,str) or len(xml)>1_000_000 or "<!" in xml:
        return []
    try:
        root=ET.fromstring(xml)
    except ET.ParseError:
        return []
    return [(e.get("name"),e.text) for e in root.iter("Item")
            if (e.get("name") or "").casefold() in CLAIM_FIELDS]


def candidate_context(patches, rasters, canonical):
    """One immutable hypothesis roster; never substring-match full names."""
    local=ov.indexed(canonical.read("source_products").to_pylist(),"scene_id")
    by_prefix=defaultdict(list)
    for scene in local:
        if normalized_name(scene)==scene:
            m=products.SENTINEL1_PATTERN.fullmatch(scene)
            if set(products.POLARIZATION_MAP[m["polarization_code"]]) & {"VV","VH"}:
                by_prefix[m["product_uid"].lower()].append(scene)
    by_patch=defaultdict(list)
    for raster in rasters:
        by_patch[raster["patch_id"]].append(raster)
    out, edges, names=[],[],set()
    for p in patches:
        match=re.fullmatch(r"([0-9a-fA-F]{4})_\d+(?:_\d+)?",p["patch_key"])
        prefix=match[1].lower() if match else None
        evidence=[]
        for k,v in (json.loads(p["metadata_json"]) if p["metadata_json"] else {}).items():
            if k.casefold() in CLAIM_FIELDS and v:
                evidence.append(dict(source="metadata_csv",field=k,value=v))
        for r in by_patch[p["patch_id"]]:
            # A mask cannot supply a SAR source product claim.
            if r["role"] in ("vv","vh"):
                for k,v in header_claims(r):
                    if v:
                        evidence.append(dict(source=r["raster_id"],field=k,value=v))
        claims=sorted({n for e in evidence if (n:=normalized_name(e["value"]))})
        bases=defaultdict(set)
        for scene in by_prefix.get(prefix,[]):
            bases[scene].add("local_full_name_uid_hypothesis")
        for scene in claims:
            bases[scene].add("explicit_source_metadata_claim")
        if evidence and (len(claims)!=1 or any(normalized_name(e["value"]) is None for e in evidence)
                         or (prefix and claims[0][-4:].lower()!=prefix)):
            status="conflicting_or_unsupported_source_claim"
        elif claims:
            status="explicit_full_name_claim_unverified"
        elif len(bases)>1:
            status="ambiguous_local_uid_candidates"
        elif bases:
            status="unique_local_uid_candidate"
        else:
            status="no_local_uid_candidate" if prefix else "unrecognized_prefix"
        for scene,basis in sorted(bases.items()):
            names.add(scene)
            edges.append(dict(patch_id=p["patch_id"],scene_id=scene,basis=sorted(basis),
                              canonical_product_present=scene in local))
        out.append(dict(patch_id=p["patch_id"],patch_key=p["patch_key"],source_split=p["source_split"],
                        prefix=prefix,source_product_status=status,candidate_scene_ids=sorted(bases),
                        explicit_product_claims=claims,claim_evidence_json=js(evidence),
                        resolved_source_product_id=None,source_window_x_px=None,source_window_y_px=None,
                        native_measurement_transform_json=None))
    return out,edges,sorted(names),local


def snapshot(root, names, fetcher=None):
    """One explicit online run creates a new immutable small metadata snapshot."""
    rows=[cdse.lookup(n,fetcher) for n in progress(names,desc="Query exact CDSE product names")]
    ident=dict(schema=SNAPSHOT_SCHEMA,endpoint=cdse.ENDPOINT,scene_ids=names,lookup_digest=digest(rows),
               generator=source.sha256(Path(cdse.__file__)))
    parent=source.directory(root,*SNAPSHOT_FAMILY,create=True)
    dest=parent/digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name
            stage.mkdir()
            write_json(stage/"lookups.json",rows)
            write_json(stage/"manifest.json",dict(schema=SNAPSHOT_SCHEMA,identity=ident,identity_sha256=dest.name,
                counts={"lookups":len(rows)},files={"lookups.json":source.sha256(stage/"lookups.json")}))
            verify_manifest(stage,SNAPSHOT_SCHEMA)
            acq.publish_directory(stage,dest)
    return dest


def load_snapshot(root,path,names):
    directory=ov.owned(root,path,SNAPSHOT_FAMILY,direct=True)
    m=verify_manifest(directory,SNAPSHOT_SCHEMA)
    rows=read_json(directory/"lookups.json")
    ident=m["identity"]
    require(set(m["files"])=={"lookups.json"} and m["counts"]=={"lookups":len(rows)} and
            ident["scene_ids"]==names and ident["endpoint"]==cdse.ENDPOINT and
            digest(rows)==ident["lookup_digest"] and [r["scene_id"] for r in rows]==names and
            all(r["query"]==cdse.query(r["scene_id"]) for r in rows),"CDSE snapshot roster or lookup evidence differs")
    return ov.ref(root,directory),ov.indexed(rows,"scene_id")


def stamp(value):
    return datetime.strptime(value,"%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)


def time_status(match, record):
    if not record or record["status"]!="exact_name_unique":
        return "not_evaluated"
    r=record["matches"][0]
    try:
        vals=[datetime.fromisoformat(r[k].replace("Z","+00:00")) for k in ("content_start","content_end")]
        if any(v.tzinfo is None for v in vals):
            return "time_unavailable"
        return ("name_time_consistent" if all(0<= (a-stamp(match[b])).total_seconds()<1
                    for a,b in zip(vals,("start_time","stop_time"))) else "name_time_conflict")
    except (ValueError,AttributeError,TypeError,OverflowError):
        return "time_unavailable"


def comparable(field,value):
    if field in ("metadata_absolute_orbit","metadata_relative_orbit"):
        return value if type(value) is int and value>0 else None
    if field=="metadata_pass" and isinstance(value,str) and value.upper() in ("ASCENDING","DESCENDING"):
        return value.upper()
    return None


def product_rows(names, local, lookups):
    result, fields=[],[]
    for name in names:
        m=products.SENTINEL1_PATTERN.fullmatch(name)
        orig=json.loads(local[name]["metadata_json"]) if name in local else {}
        record=lookups.get(name)
        status=record["status"] if record else "not_requested"
        time=time_status(m,record)
        attrs=defaultdict(list)
        if status=="exact_name_unique":
            for a in record["matches"][0]["attributes"]:
                attrs[a["name"]].append(a["value"])
        # Do not borrow field values from a record whose available identity
        # attributes contradict the exact name. Missing attributes stay missing.
        expected={"orbitNumber":int(m["absolute_orbit"]),
                  "platformSerialIdentifier":m["satellite"][-1],
                  "productType":m["acquisition_mode"]+"_"+m["product_code"]+"_"+m["processing_level"]+m["product_class"],
                  "operationalMode":m["acquisition_mode"],"instrumentMode":m["acquisition_mode"]}
        conflicts=[]
        for key,val in expected.items():
            if key in attrs and (len(attrs[key])!=1 or attrs[key][0]!=val):
                conflicts.append(key)
        pol=attrs.get("polarisationChannels",[])
        if pol and (len(pol)!=1 or not isinstance(pol[0],str) or
                    set(re.split(r"[&+,/ ]+",pol[0].upper()))!=set(products.POLARIZATION_MAP[m["polarization_code"]])):
            conflicts.append("polarisationChannels")
        identity_status=("catalogue_identity_attributes_conflict" if conflicts else
                         "name_time_and_available_identity_fields_consistent" if time=="name_time_consistent" else
                         "catalogue_identity_unverified")
        raw={k:orig.get(k) for k in LOCAL_FIELDS}
        result.append(dict(scene_id=name,canonical_product_present=name in local,platform=m["satellite"],
                  acquisition_mode=m["acquisition_mode"],product_code=m["product_code"],
                  polarization_code=m["polarization_code"],expected_polarizations=list(products.POLARIZATION_MAP[m["polarization_code"]]),
                  start_utc=stamp(m["start_time"]).isoformat(),stop_utc=stamp(m["stop_time"]).isoformat(),
                  absolute_orbit=int(m["absolute_orbit"]),data_take_id=m["data_take_id"],product_uid=m["product_uid"],
                  canonical_metadata_json=js(raw),catalogue_status=status,catalogue_time_status=time,
                  catalogue_identity_status=identity_status,
                  catalogue_evidence_json=js(record) if record else None))
        for field,value in raw.items():
            attr=FIELD_MAP.get(field)
            witnesses=attrs.get(attr,[])
            donor=comparable(field,witnesses[0]) if len(witnesses)==1 else None
            orig_normal=comparable(field,value)
            cstatus=orig.get("status_"+field) or ("present" if value is not None else "missing")
            eligible=donor is not None and identity_status=="name_time_and_available_identity_fields_consistent"
            if field=="metadata_absolute_orbit" and donor is not None and donor!=int(m["absolute_orbit"]):
                eligible=False
            if donor is not None and not eligible:
                comparison="catalogue_identity_or_time_unverified"
            elif len(witnesses)>1:
                comparison="ambiguous_catalogue_attribute"
            elif eligible:
                comparison=("missing_canonical_candidate" if value is None else
                            "agreement" if orig_normal==donor else "conflict")
            else:
                comparison="no_comparable_catalogue_evidence"
            fields.append(dict(scene_id=name,field=field,canonical_value_json=js(value) if value is not None else None,
                               canonical_status=cstatus,catalogue_attribute=attr,
                               catalogue_value_json=js(witnesses) if witnesses else None,comparison_status=comparison,
                               missing_canonical_catalogue_candidate=comparison=="missing_canonical_candidate"))
    return result,fields


def derive(patches, rasters, context, edges, names, local, lookups):
    transformations=[geo.inspect(r) for r in progress(rasters,desc="Evaluate OSSDD GeoTIFF headers")]
    by_patch=defaultdict(list)
    for r in transformations:
        by_patch[r["patch_id"]].append(r)
    patch_ix=ov.indexed(patches,"patch_id")
    for p in context:
        status,rid=geo.patch_transform(by_patch[p["patch_id"]],patch_ix[p["patch_id"]]["pair_shape_agrees"])
        p.update(header_transform_status=status,paired_header_raster_id=rid)
    products_,fields=product_rows(names,local,lookups)
    rows=dict(raster_transforms=transformations,patch_metadata=context,product_candidates=edges,
              products=products_,metadata_fields=fields)
    require(len(context)==len(patches) and len(transformations)==len(rasters),"OSSDD metadata coverage differs")
    metrics=dict(patches=len(patches),rasters=len(rasters),raster_header_status=dict(Counter(r["status"] for r in transformations)),
                 raw_tag_counts=dict(Counter(t for r in transformations for t in r["tag_ids"])),
                 tagged_rasters_by_role=dict(Counter(r["role"] for r in transformations if r["tag_ids"])),
                 affine_candidates_by_role=dict(Counter(r["role"] for r in transformations if r["affine_center"])),
                 affine_candidates_by_crs=dict(Counter(str(r["crs_epsg"]) for r in transformations if r["affine_center"])),
                 unresolved_reasons=dict(Counter(r["reason"] for r in transformations if r["reason"])),
                 patch_transform_status=dict(Counter(r["header_transform_status"] for r in context)),
                 source_product_status=dict(Counter(r["source_product_status"] for r in context)),
                 candidate_product_links=len(edges),candidate_products=len(names),
                 prefixes_with_local_product_candidates=len({p["prefix"] for p in context if any(
                     n in local for n in p["candidate_scene_ids"])}),
                 candidate_products_with_local_metadata=sum(r["canonical_product_present"] for r in products_),
                 canonical_metadata_available_by_field={f:sum(r["field"]==f and r["canonical_value_json"] is not None for r in fields)
                                                        for f in LOCAL_FIELDS},
                 catalogue_status=dict(Counter(r["catalogue_status"] for r in products_)),
                 catalogue_time_status=dict(Counter(r["catalogue_time_status"] for r in products_)),
                 catalogue_identity_status=dict(Counter(r["catalogue_identity_status"] for r in products_)),
                 catalogue_field_comparison=dict(Counter(r["comparison_status"] for r in fields)),
                 missing_canonical_catalogue_candidates=sum(r["missing_canonical_catalogue_candidate"] for r in fields),
                 missing_canonical_catalogue_candidates_by_field=dict(Counter(r["field"] for r in fields
                                                       if r["missing_canonical_catalogue_candidate"])),
                 resolved_ossdd_products=0,native_measurement_transforms=0,accepted_associations=0,
                 verified_physical_measurements=0,scope="Header and product metadata candidates only; no source-scene/window, hull, calibrated distance or label promotion.")
    tables={n:pa.Table.from_pylist(sorted(rows[n],key=lambda r:tuple(str(r[k]) for k in schema.names[:2])),schema=schema)
            for n,schema in SPECS.items()}
    return tables,metrics


def build(root, component_path, base_model, *, cdse_snapshot=None, lookup_cdse=False):
    require(not (cdse_snapshot and lookup_cdse),"Use either explicit CDSE lookup or a saved snapshot")
    root=acq.filesystem_root(Path(root))
    component=ov.Component(root,component_path)
    model=ov.owned(root,base_model,("enhancements","vtor","models"))
    model_ref=ov.ref(root,model)
    _,paths=dataset_model.open_model(root,model)
    canon_path=ov.owned(root,paths["canonical"],("enhancements","vtor","canonical",vtor_canonical.VERSION),direct=True)
    canonical=vtor_canonical.Catalog(root,canon_path)
    patches=component.read("patches").to_pylist()
    rasters=component.read("rasters").to_pylist()
    context,edges,names,local=candidate_context(patches,rasters,canonical)
    if lookup_cdse:
        cdse_snapshot=snapshot(root,names)
    snap,lookups=load_snapshot(root,cdse_snapshot,names) if cdse_snapshot else (None,{})
    ident=dict(schema=SCHEMA,component=ov.ref(root,component.directory),base_model=model_ref,
               canonical=ov.ref(root,canon_path),cdse_snapshot=snap,policy=POLICY,
               generator={p.name:source.sha256(p) for p in (Path(__file__),Path(geo.__file__),Path(cdse.__file__),Path(products.__file__))})
    parent=source.directory(root,*FAMILY,create=True)
    dest=parent/digest(ident)
    tables,metrics=derive(patches,rasters,context,edges,names,local,lookups)
    require(ov.ref(root,component.directory)==ident["component"] and ov.ref(root,model)==model_ref and
            ov.ref(root,canon_path)==ident["canonical"],"OSSDD metadata inputs changed")
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]=={n:len(t) for n,t in tables.items()} and
                set(m["files"])=={n+".parquet" for n in tables}|{"summary.json"},"OSSDD metadata manifest differs")
        for n,t in tables.items():
            require(pq.read_table(path/(n+".parquet")).equals(t),"OSSDD metadata replay differs: "+n)
        require(read_json(path/"summary.json")==metrics,"OSSDD metadata summary differs")
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name
            stage.mkdir()
            for n,t in tables.items():
                pq.write_table(t,stage/(n+".parquet"),compression="zstd")
            write_json(stage/"summary.json",metrics)
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,
                       counts={n:len(t) for n,t in tables.items()},
                       files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage)
            acq.publish_directory(stage,dest)
        compare(dest)
    return dict(metrics=metrics,digests=dict(metadata=source.sha256(dest/"manifest.json"),
                component=ident["component"]["sha256"],canonical=ident["canonical"]["sha256"],
                **({"cdse_snapshot":snap["sha256"]} if snap else {})),
                local=dict(metadata=acq.ordinary_path(dest),**({"cdse_snapshot":acq.ordinary_path(root/snap["path"])} if snap else {})))


class Catalog:
    """Read exact locally bound evidence without rerunning network lookups."""
    def __init__(self,root,directory):
        self.root=acq.filesystem_root(Path(root))
        self.directory=ov.owned(self.root,directory,FAMILY,direct=True)
        self.manifest=verify_manifest(self.directory,SCHEMA)
        self.sha=source.sha256(self.directory/"manifest.json")
        ident=self.manifest["identity"]
        for key,family in (("component",ov.FAMILY+("components",)),("base_model",("enhancements","vtor","models")),
                           ("canonical",("enhancements","vtor","canonical",vtor_canonical.VERSION)),("cdse_snapshot",SNAPSHOT_FAMILY)):
            bound=ident[key]
            if bound is not None:
                path=ov.owned(self.root,bound["path"],family)
                require(ov.ref(self.root,path)==bound,"OSSDD metadata input differs: "+key)
        require(set(self.manifest["counts"])==set(SPECS) and
                set(self.manifest["files"])=={n+".parquet" for n in SPECS}|{"summary.json"},"OSSDD metadata relation inventory differs")

    def read(self,relation,*,columns=None,filters=None):
        require(relation in SPECS,"Unknown OSSDD metadata relation")
        require(source.sha256(self.directory/"manifest.json")==self.sha,"OSSDD metadata manifest changed")
        name=relation+".parquet"
        verify_manifest(self.directory,SCHEMA,only=[name])
        p=self.directory/name
        require(pq.read_schema(p).equals(SPECS[relation]) and
                pq.ParquetFile(p).metadata.num_rows==self.manifest["counts"][relation],"OSSDD metadata schema/count differs")
        return pq.read_table(p,columns=columns,filters=filters)
