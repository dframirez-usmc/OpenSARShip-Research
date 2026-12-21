"""Build candidate SLC ground-plane rasters from verified unsplit inputs."""
import hashlib
import json
import tempfile
from pathlib import Path
from collections import Counter, defaultdict
from io import BytesIO
import numpy as np
import pandas as pd
import tifffile
from PIL import Image
from .ground_plane import ground_spacing,square_transform,transform_points,transform_angle,resample,eligibility
from .split_exports import read_partition,verify_manifest,SCHEMA,digest,plain,write_json,require
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .vqa import resolve_image_path
from . import acquisition as acq
from . import image_geometry as geo
from .unsplit_geometry_report import build_unsplit_geometry
from .angle_math import bow_orientation
from .ground_plane_manifest import fingerprint_files, verify_ground_manifest
from .runtime import image_error, ordered_map, progress

PRODUCT_SCHEMA="opensarship-ground-plane-candidate-v1"

def decode(raw, representation):
    if raw[:4] in (b"II*\x00",b"MM\x00*",b"II+\x00",b"MM\x00+"):
        with tifffile.TiffFile(BytesIO(raw)) as tf:
            if sum(np.prod(s.shape) for s in tf.series)>16000000:
                raise ValueError("Raster size limit")
            if len(tf.series)!=1:
                series=list(tf.series)
                if all(s.axes=="YX" and s.shape==series[0].shape and s.dtype==series[0].dtype for s in series):
                    return np.stack([s.asarray() for s in series],axis=-1)
                raise ValueError("Multiple TIFF series unresolved")
            s=tf.series[0]
            if s.axes=="YX": return s.asarray()
            if s.axes in ("YXS","YXC","SYX","CYX"):
                return np.moveaxis(s.asarray(),(s.axes.index("Y"),s.axes.index("X")),(0,1))
            raise ValueError("Unresolved TIFF axes")
    with Image.open(BytesIO(raw)) as im:
        if im.mode not in ("L","I","F","I;16") or getattr(im,"n_frames",1)!=1:
            raise ValueError("Unsupported scalar image encoding")
        if im.width*im.height>16000000: raise ValueError("Raster size limit")
        return np.asarray(im)

def grd_reference(rows):
    """One vote per GRDH scene; same acquisition mode, near-square spacing."""
    groups=defaultdict(lambda:defaultdict(set))
    for row in rows:
        p=parse_sentinel1_product(row["scene_id"])
        s=geo.sampling(row)
        if p.get("product_code")=="GRDH" and s is not None and abs(s[0]/s[1]-1)<=.05:
            groups[p["acquisition_mode"]][row["scene_id"]].add(tuple(map(float,s)))
    refs={}
    for mode,scenes in groups.items():
        accepted={k:list(v)[0] for k,v in scenes.items() if len(v)==1}
        if accepted:
            refs[mode]={"gsd":float(np.median(list(accepted.values()))),"scenes":accepted}
    return refs

def build(root, inputs):
    root=Path(root).resolve(); inputs=Path(inputs)
    src=verify_manifest(inputs,SCHEMA)
    require(src["identity"].get("input_mode")=="enhancements","Unsplit input required")
    geometry=build_unsplit_geometry(root,inputs)
    frame,_=read_partition(inputs,"all")
    rows=[plain(r) for r in frame.sort_values("observation_id").to_dict("records")]
    gs={r["observation_id"]:plain(r) for r in pd.read_parquet(geometry/"geometry_candidates.parquet").to_dict("records")}
    refs=grd_reference(rows)
    import scipy
    identity={"schema":PRODUCT_SCHEMA,"input_manifest":sha256_file(inputs/"manifest.json"),"geometry_manifest":sha256_file(geometry/"manifest.json"),"code":sha256_file(Path(__file__)),"math":sha256_file(Path(__file__).with_name("ground_plane.py")),"manifest_verifier":sha256_file(Path(__file__).with_name("ground_plane_manifest.py")),"numpy":np.__version__,"scipy":scipy.__version__,"tifffile":tifffile.__version__,"reference":refs}
    parent=acq.filesystem_path(root/"enhancements/imagery/slc_ground_plane/v0.1.1")
    parent.mkdir(parents=True,exist_ok=True); dest=parent/digest(identity)
    if dest.exists():
        print('Verifying existing full-footprint ground-plane product:',dest,flush=True)
        verify_ground_manifest(dest); return dest
    with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name; stage.mkdir(); (stage/"rasters").mkdir()
        records=[]; counts=Counter()
        slc=[row for row in rows if row.get('product_type')=='SLC']
        print('SLC source observations:',len(slc),'images:',sum(len(row['image_records']) for row in slc),flush=True)
        jobs=[(row,im) for row in slc for im in row['image_records']]
        require(len({im["image_id"] for _,im in jobs}) == len(jobs), "Duplicate SLC output")
        def transform(job):
            row,im = job
            mode=parse_sentinel1_product(row["scene_id"]).get("acquisition_mode")
            g=gs[row["observation_id"]]
            b=im["benchmark"]; c=im["characterization"]; reg=im.get("crop_registration") or {}
            record={"observation_id":row["observation_id"],"image_id":im["image_id"],"scene_id":row["scene_id"],"source_path":im["path"],"source_sha256":b["file_sha256"],"representation":b["image_representation"],"geometry_status":g["status"],"target_error_px":g.get("target_error_px"),**eligibility(g)}
            path=resolve_image_path(im["path"],root/"dataset")
            raw = path.read_bytes()
            require(hashlib.sha256(raw).hexdigest()==b["file_sha256"],"Source fingerprint mismatch")
            try:
                if b["image_representation"] not in ("Patch","Patch_Cal","Patch_Uint8"): raise ValueError("Unsupported representation")
                if not (im.get("geometry") or {}).get("flag_patch_shape_match"): raise ValueError("Source shape unverified")
                if mode not in refs: raise ValueError("Comparable GRDH spacing unavailable")
                spacing=ground_spacing(row.get("range_pixel_spacing_m"),row.get("azimuth_pixel_spacing_m"),row.get("sar_incidence_angle_deg"))
                a=decode(raw,b["image_representation"])
                h,w=a.shape[:2]
                if (w,h)!=(c["image_width_px"],c["image_height_px"]): raise ValueError("Decoded dimensions differ")
                center=None
                if reg.get("crop_status")=="offset_candidate": center=[reg["crop_center_x_px"],reg["crop_center_y_px"]]
                gsd=refs[mode]["gsd"]
                t,side=square_transform((h,w),spacing,gsd,center)
                out,mask=resample(a,t,side)
            except (ValueError,TypeError,OSError,RuntimeError,NotImplementedError) as exc:
                record.update(status="withheld",reason=image_error(exc))
                return record
            name=digest({"image_id":im["image_id"]})
            raster="rasters/"+name+".tif"; mask_path="rasters/"+name+"_mask.tif"
            tifffile.imwrite(stage/raster,out,metadata={"axes":"YX" if out.ndim==2 else "YXS"},photometric="minisblack" if out.ndim==2 else None)
            tifffile.imwrite(stage/mask_path,mask.astype(np.uint8),photometric="minisblack")
            require(np.array_equal(tifffile.imread(stage/raster),out),"Raster readback mismatch")
            require(np.array_equal(tifffile.imread(stage/mask_path),mask.astype(np.uint8)),"Mask readback mismatch")
            angles={"M":bow_orientation(row),"M_star":(row.get("orientation_record") or {}).get("manual_proposed_deg")}
            if record["direction"]=="conditional_pass":
                j=np.array([[g["j_east_per_x"],g["j_east_per_y"]],[g["j_north_per_x"],g["j_north_per_y"]]])
                for k,v in [("H",row.get("ais_true_heading_deg")),("C",row.get("ais_course_over_ground_deg")),("north",0)]:
                    v=geo.valid_angle(v)
                    if v is not None: angles[k]=geo.geographic_to_image(v,j)
            points={}
            if center is not None:
                points["center"]=transform_points(t,center).tolist()
                origin=np.array([reg["crop_origin_x_px"],reg["crop_origin_y_px"]])
                for k in ("head","tail"):
                    xy=[geo.number(row.get("sar_"+k+"_x")),geo.number(row.get("sar_"+k+"_y"))]
                    if all(v is not None for v in xy): points[k]=transform_points(t,np.array(xy)-origin).tolist()
            record.update(status="candidate",raster=raster,mask=mask_path,derived_sha256=sha256_file(stage/raster),mask_sha256=sha256_file(stage/mask_path),native_shape=list(a.shape),output_shape=list(out.shape),native_dtype=str(a.dtype),spacing_m=spacing.tolist(),gsd_m=gsd,incidence_deg=row["sar_incidence_angle_deg"],transform=t.tolist(),inverse=np.linalg.inv(t).tolist(),center_basis="XML conditional" if center is not None else "midpoint fallback",points=points,native_angles=angles,derived_angles={k:transform_angle(t,v) for k,v in angles.items() if v is not None},padding_fraction=float(1-mask.mean()),radiometry="complex magnitude" if np.iscomplexobj(a) else "stored scalar",interpolation="Gaussian prefilter; bilinear; nearest boundary; explicit mask",axis_basis="conditional x-range y-azimuth")
            return record

        bar=progress(ordered_map(transform, jobs),total=len(jobs),desc='SLC ground-plane images')
        for record in bar:
            records.append(record)
            counts[record["status"]] += 1
            bar.set_postfix(candidate=counts["candidate"],withheld=counts["withheld"],refresh=False)
        write_json(stage/"records.json",records)
        pd.DataFrame([{k:v for k,v in r.items() if not isinstance(v,(dict,list))} for r in records]).to_csv(stage/"review_index.csv",index=False)
        write_json(stage/"summary.json",{"counts":dict(counts),"grd_reference":refs,"reasons":dict(Counter(r.get("reason","candidate") for r in records))})
        write_json(stage/"manifest.json",{"schema":PRODUCT_SCHEMA,"identity":identity,"identity_sha256":dest.name,"files":fingerprint_files(stage,"Fingerprint ground-plane files")})
        verify_ground_manifest(stage)
        acq.publish_directory(stage,dest)
    verify_ground_manifest(dest)
    return dest
