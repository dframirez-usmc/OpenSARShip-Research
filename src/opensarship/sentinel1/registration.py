"""Initial independent native-GRD chip registration, candidate evidence only.

Search a bounded translation neighborhood of each original chip center. Test
independent source polarizations and flips, never modify chips or labels.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import tempfile
import zipfile

import numpy as np
from scipy.signal import fftconvolve

from .. import acquisition as acq, vtor_canonical
from ..ossdd.acquisition import directory
from ..ossdd.association import native_channels
from ..runtime import counted_operation, progress, timed_operation
from ..split_exports import read_json, require
from . import bulk, metadata, snapshots
from .planning import free_space

SCHEMA="opensarship-sentinel1-grd-registration-v2"
POLICY="native Patch translation only; zero-based centers; independent channel-to-polarization hypotheses; provisional evidence"
SPECS={
    "registrations":"scene_id:s observation_id:s raster_id:s chip_sha256:s native_polarization:s native_channel_count:i native_channel_index:i polarization:s polarization_evidence:s attempted_image_comparison:b error:s measurement_path:s measurement_sha256:s reported_center_x:f reported_center_y:f chip_width:i chip_height:i source_x0:i source_y0:i source_center_x:f source_center_y:f offset_x:f offset_y:f orientation:s ncc:f second_ncc:f peak_margin:f normalized_rmse:f exact_pixel_fraction:f search_radius_px:i search_boundary:b status:s",
    "polarization_consistency":"scene_id:s observation_id:s candidate_polarizations:i high_concordance_polarizations:i compared_polarizations:s max_center_disagreement_px:f status:s",
    "source_groups":"scene_id:s polarization:s measurement_path:s measurement_sha256:s status:s hypotheses:i scored_candidates:i error:s",
}
MAX_CHIP=2048
ORIENTATIONS=("identity","flip_x","flip_y","flip_xy")


def integral_sum(a,h,w):
    integral=np.pad(np.cumsum(np.cumsum(a,axis=0),axis=1),((1,0),(1,0)))
    return integral[h:,w:]-integral[:-h,w:]-integral[h:,:-w]+integral[:-h,:-w]


def match(source,chip,cx,cy,radius=64):
    """Integer pixel centers, overlap-free top-left windows, raw-value evidence.

    All orientation alternatives are retained in the ambiguity comparison; no
    radiometric fitting or interpolation can make a transformed chip exact.
    """
    require(type(radius) is int and 1<=radius<=256,"Search radius must be 1–256 pixels")
    require(source.ndim==2 and chip.ndim==2 and np.isrealobj(source) and np.isrealobj(chip)
            and np.issubdtype(source.dtype,np.number) and np.issubdtype(chip.dtype,np.number),
            "Expected real numerical single-polarization GRD rasters")
    h,w=chip.shape
    require(3<=h<=MAX_CHIP and 3<=w<=MAX_CHIP,"Unsupported native patch shape")
    require(math.isfinite(cx) and math.isfinite(cy),"Missing original chip center")
    x=int(round(cx-(w-1)/2));y=int(round(cy-(h-1)/2))
    x0=max(0,x-radius);y0=max(0,y-radius)
    x1=min(source.shape[1],x+radius+w);y1=min(source.shape[0],y+radius+h)
    if x1-x0<w or y1-y0<h:
        return dict(status="search_window_outside_raster")
    a=np.asarray(source[y0:y1,x0:x1],dtype=np.float64)
    t=np.asarray(chip,dtype=np.float64)
    if not np.isfinite(a).all() or not np.isfinite(t).all() or not np.isfinite(np.std(t)) or np.std(t)<=0:
        return dict(status="nonfinite_or_constant_patch_review")
    # Remove an overall mean before evaluating window variance to reduce
    # cancellation for large integer backgrounds.
    shifted=a-a.mean()
    n=h*w
    var=np.maximum(0,integral_sum(shifted*shifted,h,w)-integral_sum(shifted,h,w)**2/n)
    norm=np.sqrt(var)*np.linalg.norm(t-t.mean())
    peaks=[]
    for orient,template in zip(ORIENTATIONS,(t,t[:,::-1],t[::-1,:],t[::-1,::-1])):
        numerator=fftconvolve(shifted,(template-template.mean())[::-1,::-1],mode="valid")
        with np.errstate(invalid="ignore",divide="ignore"):
            scores=np.where(norm>0,np.clip(numerator/norm,-1,1),-np.inf)
        if not np.isfinite(scores).any():
            continue
        j,i=np.unravel_index(np.argmax(scores),scores.shape)
        score=float(scores[j,i])
        peaks.append((score,orient,int(i),int(j),template))
        # A second spatially distinct peak is ambiguity evidence; neighboring
        # integer shifts within two pixels are excluded only for this statistic.
        scores[max(0,j-2):j+3,max(0,i-2):i+3]=-np.inf
        if np.isfinite(scores).any():
            jj,ii=np.unravel_index(np.argmax(scores),scores.shape)
            peaks.append((float(scores[jj,ii]),orient,int(ii),int(jj),template))
    if not peaks:
        return dict(status="no_nonconstant_source_window")
    peaks.sort(key=lambda p:(-p[0],ORIENTATIONS.index(p[1]),p[3],p[2]))
    score,orientation,i,j,template=peaks[0]
    second=peaks[1][0] if len(peaks)>1 else None
    margin=score-second if second is not None else None
    window=a[j:j+h,i:i+w]
    residual=float(np.sqrt(np.mean((window-template)**2))/np.std(template))
    if not math.isfinite(residual):
        return dict(status="nonfinite_residual_review")
    exact=float(np.mean(window==template))
    sx,sy=x0+i,y0+j
    cxx,cyy=sx+(w-1)/2,sy+(h-1)/2
    # Boundary peaks may require wider search; even a high raw correlation
    # does not establish uniqueness beyond the bounded search domain.
    boundary=(i==0 and x0>0 or j==0 and y0>0 or i==a.shape[1]-w and x1<source.shape[1] or
              j==a.shape[0]-h and y1<source.shape[0])
    status=("provisional_high_concordance" if not boundary and score>=.999 and residual<=.045
            and margin is not None and margin>=.01 else "search_candidate_review")
    return dict(source_x0=sx,source_y0=sy,source_center_x=cxx,source_center_y=cyy,offset_x=cxx-cx,offset_y=cyy-cy,
                orientation=orientation,ncc=score,second_ncc=second,peak_margin=margin,
                normalized_rmse=residual,exact_pixel_fraction=exact,search_boundary=bool(boundary),status=status)


@contextmanager
def measurement_array(root,product,measurement,temp_parent,reserve,*,complex_source=False,supplemental=False,archive_sha256=None):
    """Materialize one measurement temporarily and verify its original SHA-256.

    Source ZIP remains immutable. Decode to disk rather than holding the full
    native raster in RAM, including compressed TIFF variants.
    """
    import tifffile
    with (metadata.verified_zip(root,product,supplemental=True) if supplemental else metadata.verified_zip(root,product)) as (archive,receipt,inv,indexed,read):
        require(archive_sha256 is None or receipt["archive_sha256"]==archive_sha256,"Measurement archive hash differs")
        rel=measurement["measurement_path"]
        source=indexed[rel]
        require(source["hashes"]["sha256"]==measurement["measurement_sha256"],"Measurement source hash differs")
        require(free_space(temp_parent)>=source["size_bytes"]+reserve,"Insufficient scratch free space")
        with tempfile.TemporaryDirectory(dir=temp_parent,prefix=".grd-registration-") as tmp:
            path=Path(tmp)/"measurement.tiff"
            h=hashlib.sha256()
            with zipfile.ZipFile(archive) as zf,zf.open(source["member_name"]) as inp,path.open("xb") as out:
                with timed_operation("Materialize verified measurement "+product.scene_id[-4:]+" "+measurement["polarization"]):
                    for block in iter(lambda:inp.read(8*acq.CHUNK_SIZE),b""):
                        require(free_space(temp_parent)>=len(block)+reserve,"Scratch reserve reached")
                        h.update(block);out.write(block)
            require(path.stat().st_size==source["size_bytes"] and h.hexdigest()==source["hashes"]["sha256"],
                    "Original measurement bytes differ")
            with tifffile.TiffFile(path) as tif:
                series=tif.series[0]
                shape=(measurement["height_px"],measurement["width_px"])
                require(series.shape==shape and len(tif.series)==1 and series.dtype.kind in ("c" if complex_source else "uif"),
                        "Native TIFF shape/type differs from SAFE annotation")
                try:
                    # Packed complex integers store two integer components, not
                    # NumPy's complex floating-point byte representation.
                    if complex_source and any(int(page.sampleformat)==5 for page in series.pages):
                        raise ValueError("Packed complex integer TIFF requires decoding")
                    array=tifffile.memmap(path,mode="r")
                except ValueError:
                    require(free_space(temp_parent)>=math.prod(shape)*series.dtype.itemsize+reserve,
                            "Insufficient scratch free space for TIFF decoding")
                    array=series.asarray(out=str(Path(tmp)/"decoded.dat"))
                try:
                    require(array.shape==shape and isinstance(array,np.memmap),"Unexpected native TIFF backing")
                    yield array
                finally:
                    array._mmap.close()


def channel_hypotheses(chip,bands):
    """Only known single-channel labels restrict source bands; never assume channel order."""
    count=chip.get("channel_count")
    label=(chip.get("polarization") or "").upper()
    if count not in (1,2):
        return [],"native_channel_count_review"
    if label and label not in bands:
        return [],"native_polarization_membership_review"
    explicit=count==1 and bool(label)
    return [(i,p,"explicit_single_channel_label" if explicit else "pixel_content_candidate_only")
            for p in ((label,) if explicit else bands) for i in range(count)],None


def register_channels(root,source,obs,chip,indices,radius):
    """Read and hash one canonical raster once per source band."""
    ev=json.loads(obs["evidence_json"])
    cx,cy=ev.get("center_x"),ev.get("center_y")
    if type(cx) not in (int,float) or type(cy) not in (int,float) or not all(map(math.isfinite,(cx,cy))):
        return {i:dict(status="reported_center_missing",attempted_image_comparison=False) for i in indices}
    base=dict(reported_center_x=float(cx),reported_center_y=float(cy),attempted_image_comparison=False)
    try:
        require(chip["relative_path"].startswith("dataset/"),"Chip outside canonical source tree")
        path=directory(root,*acq.safe_parts(chip["relative_path"])[:-1])/Path(chip["relative_path"]).name
        acq.check_plain(path)
        require(path.is_file() and acq.hash_file(path)==chip["sha256"],"Canonical chip hash differs")
        a=native_channels(path,chip.get("width_px"),chip.get("height_px"),chip.get("channel_count"))
        require(a is not None and all(3<=d<=MAX_CHIP for d in a.shape[:2]),"Unsupported native TIFF layout/shape")
        base.update(chip_width=a.shape[1],chip_height=a.shape[0])
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,NotImplementedError) as exc:
        return {i:dict(**base,status="native_chip_review",error=type(exc).__name__+": "+str(exc)[:240]) for i in indices}
    base["attempted_image_comparison"]=True
    return {i:dict(**base,**match(source,a[:,:,i],cx,cy,radius)) for i in indices}


def polarization_consistency(records):
    """Independent distinct native channels required for multi-band agreement."""
    observations=defaultdict(list)
    for row in records:
        observations[(row["scene_id"],row["observation_id"])].append(row)
    consistency=[]
    for (sid,oid),rows in sorted(observations.items()):
        good=defaultdict(list)
        channels=defaultdict(set)
        for row in rows:
            if row["status"]=="provisional_high_concordance":
                good[row["polarization"]].append(row)
                channels[(row["raster_id"],row["native_channel_index"])].add(row["polarization"])
        ambiguous=any(len(p)>1 for p in channels.values())
        # Do not claim independence when an alternative band was not scored.
        # Explicit band labels are already restricted by their own evidence.
        scored=defaultdict(list)
        for row in rows:
            scored[(row["raster_id"],row["native_channel_index"])].append(row)
        unique=[rs[0] for rs in good.values() if len(rs)==1 and
                len(channels[(rs[0]["raster_id"],rs[0]["native_channel_index"])])==1 and
                all(r.get("ncc") is not None for r in scored[(rs[0]["raster_id"],rs[0]["native_channel_index"])])]
        delta=None
        status="polarization_ambiguity_review" if ambiguous else "insufficient_independent_evidence"
        if not ambiguous and len(unique)>=2:
            delta=max(math.hypot(a["source_center_x"]-b["source_center_x"],a["source_center_y"]-b["source_center_y"])
                      for a in unique for b in unique)
            status="provisional_consistent" if delta<=1.0 else "polarization_disagreement_review"
        consistency.append(dict(scene_id=sid,observation_id=oid,candidate_polarizations=len({r["polarization"] for r in rows if r["polarization"]}),
            high_concordance_polarizations=len(good),compared_polarizations=",".join(sorted(r["polarization"] for r in unique)),
            max_center_disagreement_px=delta,status=status))
    return consistency


@counted_operation
def run(root,plan_path,metadata_path,*,scene=None,radius=64,reserve=25_000_000_000):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root))
    require(type(radius) is int and 1<=radius<=256,"Search radius must be 1–256")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    plan=bulk.open_plan(root,plan_path)
    metadata_path=acq.filesystem_path(root/Path(metadata_path))
    require(metadata_path.parent==directory(root,"enhancements","sentinel1","metadata"),"Use exact source metadata component")
    acq.check_plain(metadata_path)
    acq.check_plain(metadata_path/"manifest.json")
    schema=read_json(metadata_path/"manifest.json")["schema"]
    require(schema in metadata.SUPPORTED_SCHEMAS,"Unsupported source metadata schema")
    meta=snapshots.bulk_verify(metadata_path,schema)
    require(meta["identity"]["parents"]["plan"]==bulk._plan_ref(root,plan),"Metadata parent plan differs")
    mbefore=acq.hash_file(metadata_path/"manifest.json")
    measures=pq.read_table(metadata_path/"measurements.parquet").to_pylist()
    cp=directory(root,*acq.safe_parts(plan["parent"]["canonical_path"]))
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"])
    obs={r["observation_id"]:r for r in pq.read_table(cp/"observations.parquet").to_pylist()}
    selected={r["scene_id"]:(r,c) for r,c in zip(plan["rows"],plan["records"]) if r["product_type"]=="GRD" and
              (scene is None or r["scene_id"]==scene)}
    require(bool(selected),"No selected canonical GRD scenes")
    chips=defaultdict(list)
    records=[]
    raster_count=0
    source_groups=[]
    def base(sid,c,pol=None,index=None,evidence=None):
        return dict(scene_id=sid,observation_id=c["observation_id"],raster_id=c["raster_id"],
            chip_sha256=c["sha256"],native_polarization=c.get("polarization"),native_channel_count=c.get("channel_count"),
            native_channel_index=index,polarization=pol,polarization_evidence=evidence,search_radius_px=radius)
    for chip in pq.read_table(cp/"rasters.parquet",filters=[("kind","=","native"),("representation","=","Patch")]).to_pylist():
        o=obs[chip["observation_id"]]
        sid=o["scene_id"]
        if sid not in selected:
            continue
        raster_count+=1
        hypotheses,error=channel_hypotheses(chip,selected[sid][0]["polarizations"])
        if error:
            records.append(dict(**base(sid,chip),attempted_image_comparison=False,status=error))
        else:
            for index,pol,evidence in hypotheses:
                chips[(sid,pol)].append((chip,index,evidence))
    by_band=defaultdict(list)
    for m in measures:
        if m["scene_id"] in selected and m["status"]=="metadata_parsed":
            by_band[(m["scene_id"],m["polarization"])].append(m)
    scratch=directory(root,"enhancements","sentinel1",create=True)
    for (sid,pol),rows in progress(sorted(chips.items()),desc="Register GRD scene/polarization groups",report_each=True):
        _,cat=selected[sid]; available=by_band[(sid,pol)]
        group=dict(scene_id=sid,polarization=pol,hypotheses=len(rows),scored_candidates=0)
        if len(available)!=1 or cat["status"]!="eligible":
            status="source_geometry_unavailable"
            group.update(status=status,error=f"eligible={cat['status']}; parsed_band_measurements={len(available)}")
            records.extend(dict(**base(sid,c,pol,i,e),attempted_image_comparison=False,status=status,error=group["error"]) for c,i,e in rows)
            source_groups.append(group)
            continue
        m=available[0]; p=bulk._product(selected[sid][0],cat)
        group.update(measurement_path=m["measurement_path"],measurement_sha256=m["measurement_sha256"])
        group_records=[]
        grouped=defaultdict(list)
        for c,i,e in rows:
            grouped[c["raster_id"]].append((c,i,e))
        try:
            with measurement_array(root,p,m,scratch,reserve) as source:
                for hypotheses in progress(list(grouped.values()),desc="Native "+sid[-4:]+" "+pol):
                    c=hypotheses[0][0]
                    outcomes=register_channels(root,source,obs[c["observation_id"]],c,[i for _,i,_ in hypotheses],radius)
                    for c,i,e in hypotheses:
                        group_records.append(dict(**base(sid,c,pol,i,e),measurement_path=m["measurement_path"],
                            measurement_sha256=m["measurement_sha256"],**outcomes[i]))
            group.update(status="source_measurement_opened",scored_candidates=sum(r.get("ncc") is not None for r in group_records))
        except (ValueError,OSError,KeyError,RuntimeError,NotImplementedError,zipfile.BadZipFile) as exc:
            group.update(status="source_measurement_review",error=type(exc).__name__+": "+str(exc)[:240])
            group_records=[dict(**base(sid,c,pol,i,e),measurement_path=m["measurement_path"],
                        measurement_sha256=m["measurement_sha256"],attempted_image_comparison=False,
                        status=group["status"],error=group["error"]) for c,i,e in rows]
        records.extend(group_records)
        source_groups.append(group)
    require(acq.hash_file(metadata_path/"manifest.json")==mbefore,"Metadata component changed")
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"])
    consistency=polarization_consistency(records)
    summary=dict(selected_grd_products=len(selected),native_patch_rasters=raster_count,
        candidate_rows=len(records),source_measurement_groups=len(source_groups),
        source_measurement_groups_opened=sum(r["status"]=="source_measurement_opened" for r in source_groups),
        attempted_image_comparisons=sum(r["attempted_image_comparison"] for r in records),
        scored_candidates=sum(r.get("ncc") is not None for r in records),
        rasters_with_scored_candidates=len({r["raster_id"] for r in records if r.get("ncc") is not None}),
        high_concordance_candidates=sum(r["status"]=="provisional_high_concordance" for r in records),
        review_candidates=sum(r["status"]!="provisional_high_concordance" for r in records),
        observations_with_candidates=len(consistency),dual_pol_consistency_candidates=sum(r["status"]=="provisional_consistent" for r in consistency),
        dual_pol_disagreement_review=sum(r["status"]=="polarization_disagreement_review" for r in consistency),
        polarization_ambiguity_review=sum(r["status"]=="polarization_ambiguity_review" for r in consistency),
        verified_registrations=0,labels_transferred=0)
    summary.update({"status_"+status:count for status,count in sorted(Counter(r["status"] for r in records).items())})
    return snapshots.publish(root,("enhancements","sentinel1","registration"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata_manifest_sha256=mbefore,metadata_path=metadata_path.relative_to(root).as_posix(),
             selected_scene=scene,search_radius_px=radius,policy=POLICY),
        SPECS,{"registrations":records,"polarization_consistency":consistency,"source_groups":source_groups},summary,csv_tables=("registrations","polarization_consistency","source_groups"))
