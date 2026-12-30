"""Recover source sensor geometry from verified native SAFE XML, not chip labels.

Only selected XML members are decompressed and individually rehashed against
the original receipt-bound inventory. Measurement rasters are not extracted.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import zipfile

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..products import SENTINEL1_PATTERN, POLARIZATION_MAP
from ..runtime import counted_operation, progress
from ..split_exports import read_json, require
from . import acquisition, bulk, safe, snapshots
from .planning import Product, paths as pilot_paths

LEGACY_SCHEMA="opensarship-sentinel1-source-metadata-v1"
V2_SCHEMA="opensarship-sentinel1-source-metadata-v2"
V3_SCHEMA="opensarship-sentinel1-source-metadata-v3"
SCHEMA="opensarship-sentinel1-source-metadata-v4"
SUPPORTED_SCHEMAS=(LEGACY_SCHEMA,V2_SCHEMA,V3_SCHEMA,SCHEMA)
SUPPLEMENTAL_SCHEMA="opensarship-sentinel1-supplemental-metadata-v1"
SUPPLEMENTAL_FAMILY=("enhancements","sentinel1","supplemental_metadata")
MAX_XML_BYTES=64*1024**2
POLICY="verified-member-sha256; SAFE zero-based pixel centers; SLC complete terminal burst tie-point row preserved as non-raster boundary support; no calibration or geolocation correction"
SPECS={
    "products":"scene_id:s uuid:s product_type:s archive_path:s archive_sha256:s inventory_sha256:s status:s error:s measurement_count:i",
    "measurements":"scene_id:s uuid:s measurement_path:s measurement_sha256:s annotation_path:s annotation_sha256:s calibration_path:s calibration_sha256:s noise_path:s noise_sha256:s polarization:s swath:s width_px:i height_px:i range_pixel_spacing_m:f azimuth_pixel_spacing_m:f azimuth_time_interval_s:f slant_range_time_s:f incidence_mid_deg:f pixel_value:s status:s review_reasons:s geolocation_points:i geolocation_terminal_boundary_points:i bursts:i",
    "fields":"scene_id:s measurement_path:s member_path:s member_sha256:s xpath:s field:s raw_value:s numeric_value:f text_value:s unit:s status:s",
    "geolocation_points":"scene_id:s measurement_path:s member_path:s member_sha256:s xpath:s line:i pixel:i latitude:f longitude:f height_m:f incidence_deg:f elevation_deg:f azimuth_time_utc:s slant_range_time_s:f raw_fields_json:s status:s review_reasons:s",
    "orbit_vectors":"scene_id:s measurement_path:s member_path:s member_sha256:s xpath:s time_utc:s position_x_m:f position_y_m:f position_z_m:f velocity_x_m_s:f velocity_y_m_s:f velocity_z_m_s:f raw_fields_json:s status:s",
    "bursts":"scene_id:s measurement_path:s member_path:s member_sha256:s xpath:s burst_index:i azimuth_time_utc:s azimuth_anx_time_s:f first_valid_samples_json:s last_valid_samples_json:s raw_fields_json:s status:s",
}


def parse_xml(raw):
    from defusedxml import ElementTree
    require(len(raw)<=MAX_XML_BYTES,"SAFE XML exceeds bounded metadata read")
    try:
        return ElementTree.fromstring(raw,forbid_dtd=True,forbid_entities=True,forbid_external=True)
    except Exception:
        raise ValueError("Malformed or unsafe SAFE XML") from None


def children(node,name):
    return [n for n in node if safe.localname(n)==name]


def locate(node,path):
    nodes=[node]
    for name in path.split("/"):
        nodes=[c for n in nodes for c in children(n,name)]
    return nodes


def raw_text(node):
    return node.text.strip() if node.text and node.text.strip() else None


def normalized(raw,kind):
    if raw is None:
        return None
    try:
        if kind=="float":
            v=float(raw)
            return v if math.isfinite(v) else None
        if kind=="int":
            return int(raw)
        if kind=="time":
            return safe.timestamp(raw).isoformat()
        return raw
    except (ValueError,TypeError,OverflowError):
        return None


def value(node,path,kind):
    nodes=locate(node,path)
    if len(nodes)!=1:
        return None
    return normalized(raw_text(nodes[0]),kind)


def provenance(scene,measurement,member,sha):
    return dict(scene_id=scene,measurement_path=measurement,member_path=member,member_sha256=sha)


def field_row(node,path,name,kind,unit,base):
    nodes=locate(node,path)
    vals=[raw_text(n) for n in nodes]
    raw=vals[0] if len(vals)==1 else json.dumps(vals) if vals else None
    parsed=normalized(raw,kind) if len(vals)==1 else None
    status="missing" if not vals else "ambiguous" if len(vals)>1 else "invalid" if parsed is None else "present"
    row=dict(**base,xpath="/"+safe.localname(node)+"/"+path,field=name,raw_value=raw,
             numeric_value=parsed if kind in ("int","float") else None,
             text_value=parsed if kind not in ("int","float") else None,unit=unit,status=status)
    return row,parsed


# Paths are exact relative to the standard Level-1 product annotation root.
# Historic omissions stay null; unrelated repeated XML tags are not guessed.
ANNOTATION_FIELDS={
    "mission_id":("adsHeader/missionId","text",None),
    "product_type":("adsHeader/productType","text",None),
    "polarization":("adsHeader/polarisation","text",None),
    "mode":("adsHeader/mode","text",None),
    "swath":("adsHeader/swath","text",None),
    "absolute_orbit":("adsHeader/absoluteOrbitNumber","int",None),
    "data_take_id":("adsHeader/missionDataTakeId","int",None),
    "start_utc":("adsHeader/startTime","time","UTC"),
    "stop_utc":("adsHeader/stopTime","time","UTC"),
    "width_px":("imageAnnotation/imageInformation/numberOfSamples","int","px"),
    "height_px":("imageAnnotation/imageInformation/numberOfLines","int","px"),
    "range_pixel_spacing_m":("imageAnnotation/imageInformation/rangePixelSpacing","float","m"),
    "azimuth_pixel_spacing_m":("imageAnnotation/imageInformation/azimuthPixelSpacing","float","m"),
    "azimuth_time_interval_s":("imageAnnotation/imageInformation/azimuthTimeInterval","float","s"),
    "slant_range_time_s":("imageAnnotation/imageInformation/slantRangeTime","float","s"),
    "incidence_mid_deg":("imageAnnotation/imageInformation/incidenceAngleMidSwath","float","deg"),
    "pixel_value":("imageAnnotation/imageInformation/pixelValue","text",None),
    "projection":("imageAnnotation/imageInformation/projection","text",None),
    "first_line_utc":("imageAnnotation/imageInformation/productFirstLineUtcTime","time","UTC"),
    "last_line_utc":("imageAnnotation/imageInformation/productLastLineUtcTime","time","UTC"),
    "radar_frequency_hz":("generalAnnotation/productInformation/radarFrequency","float","Hz"),
    "range_sampling_rate_hz":("generalAnnotation/productInformation/rangeSamplingRate","float","Hz"),
    "pass_direction":("generalAnnotation/productInformation/pass","text",None),
    "azimuth_steering_rate_deg_s":("generalAnnotation/productInformation/azimuthSteeringRate","float","deg/s"),
    "lines_per_burst":("swathTiming/linesPerBurst","int","px"),
    "samples_per_burst":("swathTiming/samplesPerBurst","int","px"),
}


def collection(node,path):
    containers=locate(node,path.rsplit("/",1)[0])
    if not containers:
        return [],"missing"
    if len(containers)!=1:
        return [],"ambiguous"
    items=children(containers[0],path.rsplit("/",1)[1])
    raw_count=containers[0].get("count")
    count=normalized(raw_count,"int")
    return items,"present" if (raw_count is None or count==len(items)) and items else "count_or_empty_review"


def row_values(node,paths):
    raw={k:[raw_text(n) for n in locate(node,p)] for k,(p,t) in paths.items()}
    parsed={k:normalized(v[0],paths[k][1]) if len(v)==1 else None for k,v in raw.items()}
    return parsed,json.dumps(raw,sort_keys=True)


def point_rows(node,base,width,height):
    path="geolocationGrid/geolocationGridPointList/geolocationGridPoint"
    items,status=collection(node,path)
    specs={"line":("line","int"),"pixel":("pixel","int"),"latitude":("latitude","float"),
           "longitude":("longitude","float"),"height_m":("height","float"),
           "incidence_deg":("incidenceAngle","float"),"elevation_deg":("elevationAngle","float"),
           "azimuth_time_utc":("azimuthTime","time"),"slant_range_time_s":("slantRangeTime","float")}
    result=[]
    for i,element in enumerate(items,1):
        v,raw=row_values(element,specs)
        a,b,lat,lon=(v[k] for k in ("line","pixel","latitude","longitude"))
        reasons=[]
        if status!="present":
            reasons.append("geolocation_list_count_or_empty")
        for name,coordinate,size in (("line",a,height),("pixel",b,width)):
            if coordinate is None or size is None or size<=0:
                reasons.append("geolocation_"+name+"_or_dimension_missing_invalid")
            elif coordinate==size:
                reasons.append("geolocation_"+name+"_one_past_end")
            elif not 0<=coordinate<size:
                reasons.append("geolocation_"+name+"_out_of_bounds")
        for name,coordinate,limit in (("latitude",lat,90),("longitude",lon,180)):
            if coordinate is None:
                reasons.append("geolocation_"+name+"_missing_invalid")
            elif not -limit<=coordinate<=limit:
                reasons.append("geolocation_"+name+"_out_of_bounds")
        result.append(dict(**base,xpath="/product/"+path+f"[{i}]",**v,raw_fields_json=raw,
                           status="present" if not reasons else "review",review_reasons=";".join(reasons) or None))
    keys=Counter((r["line"],r["pixel"]) for r in result)
    for r in result:
        if keys[r["line"],r["pixel"]]>1:
            r["status"]="duplicate_coordinate_review"
            r["review_reasons"]=";".join(filter(None,(r["review_reasons"],"geolocation_duplicate_coordinates")))
    return result


def classify_slc_terminal(points,width,height,lines_per_burst,samples_per_burst,bursts):
    """Classify a complete source-native terminal row without changing coordinates.

    The SLC geolocation annotation's last row describes the end of the last
    burst (S1-RS-MDA-52-7441, geolocation grid DSR). The row at line=height
    is *not* an addressable raster pixel center. Require coherent burst
    dimensions, a rectangular grid spanning full range, and no other defect.
    Do not generalize this exception to GRD, nonterminal points, or SLC
    interpolation across burst overlaps.
    """
    if not (width and height and lines_per_burst and samples_per_burst==width and
            bursts and all(b["status"]=="present" for b in bursts) and
            height==lines_per_burst*len(bursts)):
        return 0
    terminal=[p for p in points if p["line"]==height]
    if not terminal or any(p["status"]!="review" or p["review_reasons"]!="geolocation_line_one_past_end" for p in terminal):
        return 0
    interior=[p for p in points if p["line"]!=height]
    if not interior or any(p["status"]!="present" for p in interior):
        return 0
    columns=sorted(p["pixel"] for p in terminal)
    rows=defaultdict(list)
    for p in interior:rows[p["line"]].append(p["pixel"])
    # Each native azimuth grid row must use exactly the same unique
    # full-width range knots. Preserve the vendor terminal coordinates.
    if (len(columns)<2 or columns[0]!=0 or columns[-1]!=width-1 or len(set(columns))!=len(columns)
            or len(rows)!=len(bursts) or min(rows)!=0 or any(sorted(v)!=columns for v in rows.values())):
        return 0
    for p in terminal:
        p.update(status="slc_terminal_boundary_support",review_reasons=None)
    return len(terminal)


def orbit_rows(node,base):
    path="generalAnnotation/orbitList/orbit"
    items,status=collection(node,path)
    specs={"time_utc":("time","time")}
    specs.update({f"position_{a}_m":("position/"+a,"float") for a in "xyz"})
    specs.update({f"velocity_{a}_m_s":("velocity/"+a,"float") for a in "xyz"})
    out=[]
    for i,e in enumerate(items,1):
        v,raw=row_values(e,specs)
        out.append(dict(**base,xpath="/product/"+path+f"[{i}]",**v,raw_fields_json=raw,
                        status="present" if status=="present" and all(x is not None for x in v.values()) else "review"))
    return out


def burst_rows(node,base,lines,samples):
    path="swathTiming/burstList/burst"
    items,status=collection(node,path)
    specs={"azimuth_time_utc":("azimuthTime","time"),"azimuth_anx_time_s":("azimuthAnxTime","float"),
           "first":("firstValidSample","text"),"last":("lastValidSample","text")}
    result=[]
    for i,e in enumerate(items):
        v,raw=row_values(e,specs)
        try:
            first,last=([int(x) for x in (v.pop(k) or "").split()] for k in ("first","last"))
        except ValueError:
            first,last=[],[]
            v.pop("first",None);v.pop("last",None)
        valid=lines is not None and samples is not None and len(first)==len(last)==lines and all(
            (a==b==-1) or 0<=a<=b<samples for a,b in zip(first,last))
        result.append(dict(**base,xpath="/product/"+path+f"[{i+1}]",burst_index=i,**v,
            first_valid_samples_json=json.dumps(first),last_valid_samples_json=json.dumps(last),raw_fields_json=raw,
            status="present" if valid and status=="present" else "review"))
    return result


def annotation(raw,product,measurement,annotation_path,sha):
    node=parse_xml(raw)
    require(safe.localname(node)=="product","Unexpected Level-1 annotation root")
    base=provenance(product.scene_id,measurement,annotation_path,sha)
    fields=[]; v={}
    for name,(path,kind,unit) in ANNOTATION_FIELDS.items():
        row,parsed=field_row(node,path,name,kind,unit,base)
        fields.append(row);v[name]=parsed
    m=SENTINEL1_PATTERN.fullmatch(product.scene_id)
    pol=next((p for p in POLARIZATION_MAP[m["polarization_code"]] if f"-{p.lower()}-" in measurement.lower()),None)
    kind="GRD" if m["product_code"].startswith("GRD") else "SLC"
    expected={"mission_id":m["satellite"],"product_type":kind,"mode":m["acquisition_mode"],
              "absolute_orbit":int(m["absolute_orbit"]),"polarization":pol,"data_take_id":int(m["data_take_id"],16)}
    identity_conflict=any(v[k] is not None and v[k]!=x for k,x in expected.items())
    # The field can be absent in historic annotations. Do not infer missing
    # geometry or accept a conflicting header for downstream registration.
    essential=("mission_id","product_type","mode","polarization","swath","width_px","height_px","range_pixel_spacing_m","azimuth_pixel_spacing_m")
    geometry_ok=all(v[k] is not None for k in essential) and all(v[k]>0 for k in essential[-4:])
    points=point_rows(node,base,v["width_px"],v["height_px"])
    orbits=orbit_rows(node,base)
    bursts=burst_rows(node,base,v["lines_per_burst"],v["samples_per_burst"])
    boundary=classify_slc_terminal(points,v["width_px"],v["height_px"],v["lines_per_burst"],v["samples_per_burst"],bursts) if kind=="SLC" and not identity_conflict and geometry_ok else 0
    status=("annotation_identity_conflict" if identity_conflict else "metadata_parsed" if geometry_ok and points and
        all(p["status"] in ("present","slc_terminal_boundary_support") for p in points) and (kind!="SLC" or bursts and all(b["status"]=="present" for b in bursts)) else "partial_metadata")
    accepted={k:v[k] for k in ("swath","width_px","height_px","range_pixel_spacing_m","azimuth_pixel_spacing_m",
                               "azimuth_time_interval_s","slant_range_time_s","incidence_mid_deg","pixel_value")}
    accepted["polarization"]=pol
    accepted["geolocation_terminal_boundary_points"]=boundary
    reasons=[]
    if identity_conflict:
        reasons.extend("identity_"+k for k,x in expected.items() if v[k] is not None and v[k]!=x)
    if not geometry_ok:
        reasons.extend("geometry_"+k for k in essential if v[k] is None or (k in essential[-4:] and v[k]<=0))
    if not points:
        reasons.append("geolocation_empty")
    reasons.extend(sorted({reason for point in points for reason in (point.get("review_reasons") or "").split(";") if reason}))
    if kind=="SLC":
        if not bursts:
            reasons.append("burst_empty")
        if any(b["status"]!="present" for b in bursts):
            reasons.append("burst_valid_samples_or_count")
    accepted["review_reasons"]=";".join(reasons) or None
    return accepted,fields,points,orbits,bursts,status


@contextmanager
def verified_zip(root,product,*,supplemental=False):
    """Read either bulk or previously verified legacy pilot source without copying."""
    folder=bulk._folder(root,product,supplemental=supplemental)/product.uuid
    if folder.exists() or folder.is_symlink():
        r=bulk.verify_receipt(root,folder,product,supplemental=supplemental)
        inv=read_json(folder/"inventory.json")
    else:
        require(not supplemental,"Verified supplemental archive not retained")
        folder=pilot_paths(root,product)[0]
        require(folder.is_dir(),"Verified source archive not retained")
        acq.check_plain(folder)
        acq.check_plain(folder/"receipt.json")
        old=read_json(folder/"receipt.json")
        p=Product(**old["product"])
        require(p.scene_id==product.scene_id and p.uuid==product.uuid,"Pilot source identity differs")
        r,inv=acquisition.verify_published(root,folder,p,old["parent"])
    archive=folder/product.archive_name
    indexed={x["relative_path"]:x for x in inv["files"]}
    with zipfile.ZipFile(archive) as zf:
        entries=safe.members(zf,product,max_bytes=safe.MAX_ARCHIVE_AUDIT_BYTES)
        require(set(entries)==set(indexed),"SAFE ZIP directory differs from verified inventory")
        for name,entry in entries.items():
            i=indexed[name]
            require(i["size_bytes"]==entry.file_size and i["crc32"]==f"{entry.CRC:08x}" and
                i["member_name"]==entry.filename,"SAFE ZIP member directory differs")
        def read(name):
            row=indexed[name]; entry=entries[name]
            require(entry.file_size<=MAX_XML_BYTES,"SAFE XML exceeds bounded metadata read")
            raw=zf.read(entry)
            require(hashlib.sha256(raw).hexdigest()==row["hashes"]["sha256"],"SAFE XML member hash differs")
            return raw
        yield archive,r,inv,indexed,read


def recover_one(root,product,*,supplemental=False):
    tables={k:[] for k in SPECS}
    with (verified_zip(root,product,supplemental=True) if supplemental else verified_zip(root,product)) as (archive,r,inv,indexed,read):
        manifest=read("manifest.safe")
        identity=safe.manifest_identity(safe.parse_manifest_xml(manifest),product)
        product_row=dict(scene_id=product.scene_id,uuid=product.uuid,product_type=identity["product_type"],
            archive_path=archive.relative_to(root).as_posix(),archive_sha256=r["archive_sha256"],
            inventory_sha256=inv["inventory_sha256"],status="metadata_parsed",error=None,measurement_count=0)
        # Preserve manifest field-level evidence via exact indexed local-name XML paths.
        xml=safe.parse_manifest_xml(manifest)
        manifest_fields={"familyName","number","productType","mode","transmitterReceiverPolarisation",
            "startTime","stopTime","orbitNumber","relativeOrbitNumber","missionDataTakeID","pass","sliceNumber","totalSlices"}
        base=provenance(product.scene_id,None,"manifest.safe",indexed["manifest.safe"]["hashes"]["sha256"])
        def walk(node,path):
            name=safe.localname(node)
            if name in manifest_fields and raw_text(node):
                tables["fields"].append(dict(**base,xpath=path,field="manifest."+name,raw_value=raw_text(node),
                    numeric_value=None,text_value=raw_text(node),unit=None,status="present"))
            counts=Counter()
            for child in node:
                n=safe.localname(child);counts[n]+=1;walk(child,path+"/"+n+f"[{counts[n]}]")
        walk(xml,"/XFDU")
        refs={x["relative_path"] for x in inv["safe_evidence"]["references"]}
        measurements=[n for n in sorted(refs) if n.startswith("measurement/") and n.lower().endswith((".tif",".tiff"))]
        for name in measurements:
            stem=Path(name).stem
            a="annotation/"+stem+".xml"
            c="annotation/calibration/calibration-"+stem+".xml"
            n="annotation/calibration/noise-"+stem+".xml"
            measurement=dict(scene_id=product.scene_id,uuid=product.uuid,measurement_path=name,
                measurement_sha256=indexed[name]["hashes"]["sha256"], annotation_path=a,
                annotation_sha256=indexed[a]["hashes"]["sha256"],calibration_path=c,
                calibration_sha256=indexed[c]["hashes"]["sha256"],noise_path=n,noise_sha256=indexed[n]["hashes"]["sha256"])
            try:
                v,fields,points,orbits,bursts,status=annotation(read(a),product,name,a,measurement["annotation_sha256"])
                measurement.update(v,status=status,geolocation_points=len(points),bursts=len(bursts))
                for k,rows in (("fields",fields),("geolocation_points",points),("orbit_vectors",orbits),("bursts",bursts)):
                    tables[k].extend(rows)
            except (ValueError,KeyError,OSError,zipfile.BadZipFile) as exc:
                measurement.update(status="metadata_member_review",geolocation_points=0,bursts=0,
                    review_reasons="annotation_member_"+type(exc).__name__)
            # A malformed companion must not erase valid annotation evidence.
            for companion,sha in ((c,measurement["calibration_sha256"]),(n,measurement["noise_sha256"])):
                try:
                    node=parse_xml(read(companion))
                    for child in node:
                        tag=safe.localname(child)
                        if tag.endswith("VectorList"):
                            raw=child.get("count"); count=normalized(raw,"int")
                            tables["fields"].append(dict(**provenance(product.scene_id,name,companion,sha),
                                xpath="/"+safe.localname(node)+"/"+tag+"/@count",field=tag+".count",
                                raw_value=raw,numeric_value=count,text_value=None,unit="vectors",
                                status="present" if count==len(child) else "review"))
                except (ValueError,KeyError,OSError,zipfile.BadZipFile) as exc:
                    if measurement["status"]=="metadata_parsed":
                        measurement["status"]="metadata_member_review"
                    reason=("calibration" if companion==c else "noise")+"_member_"+type(exc).__name__
                    measurement["review_reasons"]=";".join(filter(None,(measurement.get("review_reasons"),reason)))
            tables["measurements"].append(measurement)
        product_row["measurement_count"]=len(measurements)
        if not measurements or any(r["status"]!="metadata_parsed" for r in tables["measurements"]):
            product_row["status"]="partial_metadata"
        tables["products"].append(product_row)
    return tables


@counted_operation
def run(root,plan_path,*,supplemental=False,scope="all"):
    root=acq.filesystem_root(Path(root))
    require(scope in ("all","GRD","SLC") and (supplemental or scope=="all"),"Scope is available only for supplemental metadata")
    if supplemental:
        from . import supplemental as sp
        plan=sp.open_plan(root,plan_path)
    else:
        plan=bulk.open_plan(root,plan_path)
    selected=[(r,c) for r,c in zip(plan["rows"],plan["records"]) if scope=="all" or r["product_type"]==scope]
    require(bool(selected),"No products in selected metadata scope")
    tables={k:[] for k in SPECS}
    for row,cat in progress(selected,desc="Recover verified SAFE metadata"):
        if cat["status"]!="eligible":
            tables["products"].append(dict(scene_id=row["scene_id"],product_type=row["product_type"],status="catalogue_blocked"))
            continue
        p=bulk._product(row,cat)
        try:
            recovered=recover_one(root,p,supplemental=True) if supplemental else recover_one(root,p)
            for k in tables:
                tables[k].extend(recovered[k])
        except (OSError,ValueError,KeyError,zipfile.BadZipFile):
            tables["products"].append(dict(scene_id=p.scene_id,uuid=p.uuid,product_type=row["product_type"],
                status="source_archive_unverified",error="missing archive, receipt, inventory or member integrity"))
    summary=dict(canonical_products=len(plan["rows"]),products_with_verified_metadata_source=sum(bool(r.get("archive_sha256")) for r in tables["products"]),
        products_metadata_parsed=sum(r["status"]=="metadata_parsed" for r in tables["products"]),
        products_review=sum(r["status"]!="metadata_parsed" for r in tables["products"]),
        measurement_assets=len(tables["measurements"]),measurements_metadata_parsed=sum(r["status"]=="metadata_parsed" for r in tables["measurements"]),
        geolocation_grid_points=len(tables["geolocation_points"]),orbit_vectors=len(tables["orbit_vectors"]),
        slc_bursts=len(tables["bursts"]),field_provenance_rows=len(tables["fields"]),archive_payload_bytes=0,verified_registrations=0)
    summary.update({"review_"+reason:n for reason,n in sorted(Counter(r for m in tables["measurements"]
        for r in (m.get("review_reasons") or "").split(";") if r).items())})
    # Persist compact point-level diagnostics separately for review without exporting
    # the entire field provenance relation as CSV.
    tables["geolocation_review"]=[r for r in tables["geolocation_points"] if r["status"] not in ("present","slc_terminal_boundary_support")]
    tables["slc_terminal_boundary"]=[r for r in tables["geolocation_points"] if r["status"]=="slc_terminal_boundary_support"]
    specs=dict(SPECS,geolocation_review=SPECS["geolocation_points"],slc_terminal_boundary=SPECS["geolocation_points"])
    summary["geolocation_review_points"]=len(tables["geolocation_review"])
    summary["slc_terminal_boundary_points"]=len(tables["slc_terminal_boundary"])
    summary["slc_terminal_boundary_measurements"]=sum(bool(m.get("geolocation_terminal_boundary_points")) for m in tables["measurements"])
    if supplemental:
        summary.pop("canonical_products")
        summary.update(supplemental_products=len(plan["rows"]),selected_products=len(selected))
        family,schema,parents=SUPPLEMENTAL_FAMILY,SUPPLEMENTAL_SCHEMA,dict(supplemental_plan=bulk._plan_ref(root,plan),scope=scope,policy=POLICY)
    else:
        family,schema,parents=("enhancements","sentinel1","metadata"),SCHEMA,dict(plan=bulk._plan_ref(root,plan),policy=POLICY)
    return snapshots.publish(root,family,schema,parents,specs,tables,summary,csv_tables=("products","measurements","geolocation_review","slc_terminal_boundary"))
