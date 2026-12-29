"""Initial independent native-GRD chip registration, candidate evidence only.

Search a bounded translation neighborhood of each original chip center. Test
independent source polarizations and flips, never modify chips or labels.
"""
from collections import defaultdict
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
from ..runtime import progress
from ..split_exports import require
from . import bulk, metadata, snapshots
from .planning import free_space

SCHEMA="opensarship-sentinel1-grd-registration-v1"
POLICY="native Patch translation only; zero-based centers; independent polarization; provisional evidence"
SPECS={
    "registrations":"scene_id:s observation_id:s raster_id:s chip_sha256:s polarization:s measurement_path:s measurement_sha256:s reported_center_x:f reported_center_y:f chip_width:i chip_height:i source_x0:i source_y0:i source_center_x:f source_center_y:f offset_x:f offset_y:f orientation:s ncc:f second_ncc:f peak_margin:f normalized_rmse:f exact_pixel_fraction:f search_radius_px:i search_boundary:b status:s",
    "polarization_consistency":"scene_id:s observation_id:s candidate_polarizations:i high_concordance_polarizations:i compared_polarizations:s max_center_disagreement_px:f status:s",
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
def measurement_array(root,product,measurement,temp_parent,reserve):
    """Materialize one measurement temporarily and verify its original SHA-256.

    Source ZIP remains immutable. Decode to disk rather than holding the full
    native raster in RAM, including compressed TIFF variants.
    """
    import tifffile
    with metadata.verified_zip(root,product) as (archive,receipt,inv,indexed,read):
        rel=measurement["measurement_path"]
        source=indexed[rel]
        require(source["hashes"]["sha256"]==measurement["measurement_sha256"],"Measurement source hash differs")
        require(free_space(temp_parent)>=source["size_bytes"]+reserve,"Insufficient scratch free space")
        with tempfile.TemporaryDirectory(dir=temp_parent,prefix=".grd-registration-") as tmp:
            path=Path(tmp)/"measurement.tiff"
            h=hashlib.sha256()
            with zipfile.ZipFile(archive) as zf,zf.open(source["member_name"]) as inp,path.open("xb") as out:
                for block in iter(lambda:inp.read(acq.CHUNK_SIZE),b""):
                    require(free_space(temp_parent)>=len(block)+reserve,"Scratch reserve reached")
                    h.update(block);out.write(block)
            require(path.stat().st_size==source["size_bytes"] and h.hexdigest()==source["hashes"]["sha256"],
                    "Original measurement bytes differ")
            with tifffile.TiffFile(path) as tif:
                series=tif.series[0]
                shape=(measurement["height_px"],measurement["width_px"])
                require(series.shape==shape and len(tif.series)==1 and series.dtype.kind in "uif",
                        "Native TIFF shape/type differs from SAFE annotation")
                try:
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


def register_chip(root,source,obs,chip,radius):
    import tifffile
    ev=json.loads(obs["evidence_json"])
    cx,cy=ev.get("center_x"),ev.get("center_y")
    if type(cx) not in (int,float) or type(cy) not in (int,float) or not all(map(math.isfinite,(cx,cy))):
        return dict(status="reported_center_missing")
    base=dict(reported_center_x=float(cx),reported_center_y=float(cy))
    path=directory(root,*acq.safe_parts(chip["relative_path"])[:-1])/Path(chip["relative_path"]).name
    try:
        require(chip["relative_path"].startswith("dataset/"),"Chip outside canonical source tree")
        acq.check_plain(path)
        require(path.is_file() and acq.hash_file(path)==chip["sha256"],"Canonical chip hash differs")
        with tifffile.TiffFile(path) as f:
            series=f.series[0]
            require(len(f.series)==1 and len(series.shape)==2 and all(3<=d<=MAX_CHIP for d in series.shape),
                    "Unsupported chip shape")
            a=series.asarray()
        base.update(chip_width=a.shape[1],chip_height=a.shape[0])
        return dict(**base,**match(source,a,cx,cy,radius))
    except (OSError,ValueError,KeyError,TypeError,tifffile.TiffFileError):
        return dict(**base,status="native_chip_review")


def run(root,plan_path,metadata_path,*,scene=None,radius=64,reserve=25_000_000_000):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root))
    require(type(radius) is int and 1<=radius<=256,"Search radius must be 1–256")
    require(type(reserve) is int and reserve>=1_000_000_000,"Scratch reserve must be at least 1 GB")
    plan=bulk.open_plan(root,plan_path)
    metadata_path=acq.filesystem_path(root/Path(metadata_path))
    require(metadata_path.parent==directory(root,"enhancements","sentinel1","metadata"),"Use exact source metadata component")
    meta=snapshots.bulk_verify(metadata_path,metadata.SCHEMA)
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
    for chip in pq.read_table(cp/"rasters.parquet",filters=[("kind","=","native"),("representation","=","Patch")]).to_pylist():
        o=obs[chip["observation_id"]]
        if o["scene_id"] in selected:
            chips[(o["scene_id"],(chip["polarization"] or "").upper())].append(chip)
    by_band=defaultdict(list)
    for m in measures:
        if m["scene_id"] in selected and m["status"]=="metadata_parsed":
            by_band[(m["scene_id"],m["polarization"])].append(m)
    scratch=directory(root,"enhancements","sentinel1",create=True)
    records=[]
    for (sid,pol),rows in progress(sorted(chips.items()),desc="Register GRD scene/polarization groups"):
        _,cat=selected[sid]; available=by_band[(sid,pol)]
        def base(c):
            return dict(scene_id=sid,observation_id=c["observation_id"],raster_id=c["raster_id"],
                        chip_sha256=c["sha256"],polarization=pol,search_radius_px=radius)
        if len(available)!=1 or cat["status"]!="eligible":
            records.extend(dict(**base(c),status="source_geometry_unavailable") for c in rows)
            continue
        m=available[0]; p=bulk._product(selected[sid][0],cat)
        group_records=[]
        try:
            with measurement_array(root,p,m,scratch,reserve) as source:
                for c in progress(rows,desc="Native "+sid[-4:]+" "+pol):
                    group_records.append(dict(**base(c),measurement_path=m["measurement_path"],
                        measurement_sha256=m["measurement_sha256"],**register_chip(root,source,obs[c["observation_id"]],c,radius)))
        except (ValueError,OSError,KeyError,zipfile.BadZipFile):
            group_records=[dict(**base(c),status="source_measurement_review") for c in rows]
        records.extend(group_records)
    require(acq.hash_file(metadata_path/"manifest.json")==mbefore,"Metadata component changed")
    bulk._plain_manifest(cp,vtor_canonical.SCHEMA,only=["observations.parquet","rasters.parquet"])
    # Cross-polarization checks compare independent candidates only; never
    # use one polarization's solution to create another.
    observations=defaultdict(list)
    for row in records:
        observations[(row["scene_id"],row["observation_id"])].append(row)
    consistency=[]
    for (sid,oid),rows in sorted(observations.items()):
        good=defaultdict(list)
        for row in rows:
            if row["status"]=="provisional_high_concordance":
                good[row["polarization"]].append(row)
        unique=[rs[0] for rs in good.values() if len(rs)==1]
        delta=None
        status="insufficient_independent_evidence"
        if len(unique)>=2:
            delta=max(math.hypot(a["source_center_x"]-b["source_center_x"],a["source_center_y"]-b["source_center_y"])
                      for a in unique for b in unique)
            status="provisional_consistent" if delta<=1.0 else "polarization_disagreement_review"
        consistency.append(dict(scene_id=sid,observation_id=oid,candidate_polarizations=len({r["polarization"] for r in rows}),
            high_concordance_polarizations=len(good),compared_polarizations=",".join(sorted(r["polarization"] for r in unique)),
            max_center_disagreement_px=delta,status=status))
    # All selected native Patch raster occurrences accounted for; polarizations
    # remain independent even when their candidates disagree.
    summary=dict(selected_grd_products=len(selected),native_patch_rasters=sum(map(len,chips.values())),
        candidate_rows=len(records),high_concordance_candidates=sum(r["status"]=="provisional_high_concordance" for r in records),
        review_candidates=sum(r["status"]!="provisional_high_concordance" for r in records),
        observations_with_candidates=len(consistency),dual_pol_consistency_candidates=sum(r["status"]=="provisional_consistent" for r in consistency),
        dual_pol_disagreement_review=sum(r["status"]=="polarization_disagreement_review" for r in consistency),
        verified_registrations=0,labels_transferred=0)
    return snapshots.publish(root,("enhancements","sentinel1","registration"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata_manifest_sha256=mbefore,metadata_path=metadata_path.relative_to(root).as_posix(),
             selected_scene=scene,search_radius_px=radius,policy=POLICY),
        SPECS,{"registrations":records,"polarization_consistency":consistency},summary,csv_tables=("registrations","polarization_consistency"))
