"""Local visual review of geographic-to-image candidates; never modifies VQA labels."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
from io import BytesIO
import hashlib
import math
import tempfile
import random

import numpy as np
import pandas as pd
import tifffile
from PIL import Image

from . import acquisition as acq
from . import image_geometry as geo
from .pipeline import sha256_file
from .products import parse_sentinel1_product
from .runtime import progress
from .split_exports import (SCHEMA as INPUT_SCHEMA, digest, plain, read_partition,
                            verify_manifest, write_json, require)
from .vqa import bow_orientation, resolve_image_path

VERSION="0.4.0"
SCHEMA="opensarship-geometry-visual-review-v3"
STRATUM_FIELDS=("product_code","polarization_code","polarization","representation",
                "format","orbit_pass","source_dataset","geometry_tier")
COLORS={"up":"white","north":"#54e5ff","heading":"#52ff7b",
        "course":"#ffb447","manual":"#ff78e5"}
J_KEYS=("j_east_per_x","j_east_per_y","j_north_per_x","j_north_per_y")


def angle(value):
    value=geo.number(value)
    return value%360 if value is not None else None


def signed_difference(a,b):
    return (a-b+180)%360-180 if a is not None and b is not None else None


def direction_vector(degrees,length):
    theta=math.radians(degrees)
    return length*math.sin(theta),-length*math.cos(theta)


def geometry_tier(record):
    if record["status"]=="candidate": return "GRD_candidate"
    if record["status"]=="slc_frame_unverified": return "SLC_unverified_fit"
    return "rejected"


def strata(rows,geometry,*,candidates_only=False,review_mode="all"):
    """One image per entry, including all actually represented product/pol/format groups."""
    groups=defaultdict(list)
    parsed_cache={}
    for row in rows:
        if row["reconstruction_record"]["object_status"]!="ship_candidate_not_independently_verified":
            continue
        oid=row["observation_id"]; g=geometry[oid]
        tier=geometry_tier(g)
        if candidates_only and tier!="GRD_candidate": continue
        if review_mode!="all":
            from .orientation_enhancements import adjudicate
            label=adjudicate(row,g)
            mode=label["angular_mode"] if label["flag_orientation_candidate"] else "quarantine"
            if mode!=review_mode: continue
        scene=row["scene_id"]
        if scene not in parsed_cache:
            parsed_cache[scene]=parse_sentinel1_product(scene)
        p=parsed_cache[scene]
        for image in row["image_records"]:
            b,c=image["benchmark"],image["characterization"]
            if b.get("flag_image_usable") is not True or c.get("decode_status")!="ok": continue
            if not c.get("image_format"): continue
            key=(p.get("product_code") or row["product_type"],p.get("polarization_code") or "unknown",
                 b.get("resolved_polarization") or "native_multiband",b["image_representation"],
                 c["image_format"],row.get("metadata_pass") or "unknown",b.get("source_dataset") or "unknown",tier)
            groups[key].append((row,image,g))
    return groups


def stratified_sample(groups,seed,per_stratum):
    require(per_stratum>0,"Samples per stratum must be positive")
    rng=random.Random(seed)
    selected=[];counts=[]
    for key,pop in sorted(groups.items()):
        pop=sorted(pop,key=lambda item:item[1]["image_id"])
        # Favor distinct observations inside a stratum rather than repeated views.
        by_obs=defaultdict(list)
        for item in pop: by_obs[item[0]["observation_id"]].append(item)
        ids=sorted(by_obs)
        chosen=[rng.choice(by_obs[oid]) for oid in rng.sample(ids,min(per_stratum,len(ids)))]
        selected.extend((key,*item) for item in chosen)
        counts.append({**dict(zip(STRATUM_FIELDS,key)),"eligible_images":len(pop),
                       "eligible_observations":len(ids),"sampled_images":len(chosen)})
    return selected,counts


def decode_display(raw,expected_format,representation):
    """Signature dispatch and display-only normalization, without geometric transforms.
    Numeric multiband composites do not assign unknown polarization band order.
    """
    signatures=(b"II\x2a\x00",b"MM\x00\x2a",b"II\x2b\x00",b"MM\x00\x2b")
    color=False
    if raw.startswith(signatures):
        fmt="TIFF"
        with tifffile.TiffFile(BytesIO(raw)) as tf:
            series=list(tf.series)
            require(bool(series),"Empty TIFF")
            require(sum(math.prod(s.shape) for s in series)<=16_000_000,"Display array limit exceeded")
            if len(series)>1:
                require(all(s.axes=="YX" and s.shape==series[0].shape and s.dtype==series[0].dtype for s in series),
                        "Unresolved multiple TIFF series")
                a=np.stack([s.asarray() for s in series],axis=-1)
            else:
                s=series[0];axes=s.axes;a=s.asarray()
                if axes=="YX" and a.ndim==2: pass
                elif a.ndim==3 and len(axes)==3 and axes.count("Y")==axes.count("X")==1:
                    k=next(i for i in range(3) if axes[i] not in "YX")
                    require(axes[k] in "SC" or (axes[k] in "QI" and len(s.pages)==a.shape[k]),
                            "Unresolved TIFF channel axis")
                    a=np.moveaxis(a,(axes.index("Y"),axes.index("X"),k),(0,1,2))
                else: raise ValueError("Unresolved TIFF spatial axes")
            color=(representation=="Patch_RGB" and a.ndim==3 and a.shape[-1] in (3,4)
                   and a.dtype==np.uint8 and tf.pages[0].photometric is not None
                   and tf.pages[0].photometric.name=="RGB")
    else:
        with Image.open(BytesIO(raw)) as im:
            fmt=im.format
            require(im.width*im.height*max(1,len(im.getbands()))<=16_000_000,"Display array limit exceeded")
            require(getattr(im,"n_frames",1)==1,"Unexpected multiple image frames")
            if im.mode in ("P","RGB","RGBA","CMYK","YCbCr"):
                a=np.asarray(im.convert("RGB"));color=True
            else:
                a=np.asarray(im)
                if im.mode=="LA": a=a[...,0]
    require(fmt==expected_format,"Image signature differs from characterized format")
    require(a.ndim in (2,3) and all(a.shape),"Invalid display shape")
    require(a.dtype.kind in "buifc","Unsupported display dtype")
    if color:
        return a[...,:3].copy(),"native RGB display (no contrast stretch)"
    if a.dtype==np.uint8 and (a.ndim==2 or a.shape[-1]==1):
        return a.reshape(a.shape[:2]).astype(np.float32)/255.,"native uint8 / 255"
    complex_data=np.iscomplexobj(a)
    values=np.abs(a).astype(np.float64) if complex_data else a.astype(np.float64)
    note="complex magnitude" if complex_data else "stored scalar"
    if values.ndim==3:
        if values.shape[-1]==1: values=values[...,0]
        else:
            values=np.sqrt(np.mean(values**2,axis=-1))
            note+="; band RMS (order unspecified)"
    good=np.isfinite(values)
    require(good.any(),"No finite display values")
    lo,hi=np.percentile(values[good],[1,99])
    if hi<=lo: lo,hi=float(values[good].min()),float(values[good].max())
    if hi<=lo:
        return np.full(values.shape,.5,dtype=np.float32),note+"; constant"
    result=np.zeros(values.shape,dtype=np.float32)
    result[good]=np.clip((values[good]-lo)/(hi-lo),0,1)
    return result,note+"; 1–99% stretch"


def anchor(row,image,w,h):
    """Native-axis sorted-bounds candidate, with explicit midpoint fallback."""
    from .orientation_enhancements import crop_registration
    c=crop_registration(row,image,w,h)
    if c["crop_status"]=="offset_candidate":
        return (c["crop_center_x_px"],c["crop_center_y_px"],"XML sorted bounds (assumed native axes)",True,
                (c["crop_origin_x_px"],c["crop_origin_y_px"]))
    return (w-1)/2,(h-1)/2,"geometric midpoint; source registration unverified",False,None


def bearings(row,g):
    """Report only accepted-fit candidates or explicitly withheld SLC hypotheses.
    Never turn a rejected Jacobian into an apparent geographic measurement.
    """
    heading=geo.valid_angle(row.get("ais_true_heading_deg"))
    course=geo.valid_angle(row.get("ais_course_over_ground_deg"))
    manual=bow_orientation(row)
    north=h=c=None
    source="unavailable: "+g["status"]
    if g["status"] in ("candidate","slc_frame_unverified"):
        values=[geo.number(g.get(k)) for k in J_KEYS]
        require(all(v is not None for v in values),"Missing Jacobian for fitted geometry")
        j=np.asarray(values).reshape(2,2)
        north=geo.geographic_to_image(0,j)
        h=geo.geographic_to_image(heading,j) if heading is not None else None
        c=geo.geographic_to_image(course,j) if course is not None else None
        source="GRD candidate" if g["status"]=="candidate" else "SLC hypothesis ONLY (withheld)"
        if g["status"]=="candidate":
            for key,val in (("candidate_north_image_deg",north),("candidate_ais_image_heading_deg",h),
                            ("candidate_ais_image_course_deg",c)):
                stored=geo.number(g.get(key))
                if val is not None:
                    require(stored is not None and geo.circular_error(val,stored)<1e-7,"Stored bearing differs from Jacobian")
    error=geo.circular_error(h,manual) if h is not None and manual is not None else None
    naive=(heading+north)%360 if heading is not None and north is not None else None
    return {"geometry_basis":source,"heading_true_deg":heading,"course_true_deg":course,
            "north_image_deg":north,"heading_image_deg":h,"course_image_deg":c,"manual_image_deg":manual,
            "author_north_direction_deg":geo.number(row.get("sar_north_direction_deg")),
            "author_chip_direction_deg":geo.number(row.get("sar_chip_direction_deg")),
            "speed_knots":geo.number(row.get("ais_speed_over_ground_knots")),
            "heading_minus_manual_signed_deg":signed_difference(h,manual),
            "heading_manual_directed_error_deg":error,
            "heading_manual_axial_error_deg":min(error,180-error) if error is not None else None,
            "heading_plus_180_error_deg":geo.circular_error((h+180)%360,manual) if error is not None else None,
            "course_minus_heading_image_deg":signed_difference(c,h),
            "course_minus_heading_true_deg":signed_difference(course,heading),
            "naive_heading_plus_north_deg":naive,
            "jacobian_minus_naive_heading_deg":signed_difference(h,naive),
            "target_error_px":geo.number(g.get("target_error_px")),
            "corner_direction_error_deg":geo.number(g.get("corner_direction_error_deg"))}


def fmt(value,unit="°"):
    return "N/A" if value is None else f"{value:.1f}{unit}"


def render_page(items,path):
    """Two vessel rows maximum: four image panels plus diagnostic text."""
    require(1<=len(items)<=2,"Maximum four image panels per page")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib import patheffects
    from .metric_grid import draw_grid
    fig=Figure(figsize=(17,5.7*len(items)+.8),layout="constrained")
    FigureCanvasAgg(fig)
    axes=fig.subplots(len(items),3,squeeze=False,gridspec_kw={"width_ratios":[1,1,1.43]})
    fig.suptitle("OpenSARShip — Geographic-to-Image Geometry Review\n"
                 "Exploratory overlays only • no coordinate correction or VQA acceptance",fontsize=15)
    for (display,meta,row,image),axs in zip(items,axes):
        raw_ax,overlay,info=axs
        h,w=display.shape[:2]
        for ax in (raw_ax,overlay):
            ax.imshow(display,cmap="gray",vmin=0,vmax=1,origin="upper",interpolation="nearest",aspect="equal")
            ax.set_xlim(-.5,w-.5);ax.set_ylim(h-.5,-.5);ax.set_axis_off()
        raw_ax.set_title("Original raster",fontsize=11)
        x,y=meta["anchor_x_px"],meta["anchor_y_px"]
        draw_grid(overlay,meta,w,h)
        # Keep arrows within the image where possible; all lengths are illustrative.
        length=min(.40*min(w,h),max(.25,.9*min(x+.5,y+.5,w-.5-x,h-.5-y)))
        registered=meta["anchor_source_offset"] and meta["geometry_status"]=="candidate"
        arrows=[("up","UP",0,1.0),("north","N",meta["north_image_deg"],.90),
                ("heading","H",meta["heading_image_deg"],.78),("course","C",meta["course_image_deg"],.62),
                ("manual","M",meta["manual_image_deg"],.48),
                ("enhanced","M*",meta.get("manual_proposed_deg"),.69)]
        for name,label,degree,scale in arrows:
            if degree is None: continue
            dx,dy=direction_vector(degree,length*scale)
            end=(x+dx,y+dy)
            eligible={"heading":meta.get("flag_heading_eligible"),"course":meta.get("flag_course_eligible"),"manual":meta.get("flag_manual_orientation_eligible")}.get(name)
            if name=="manual" and meta.get("manual_reversal_proposed") is True: eligible=False
            style="--" if eligible is False else "-" if name=="up" or (registered and name!="manual") else "--"
            if eligible is False: label+=" (held)"
            color=COLORS.get(name,"#fff36b")
            artist=overlay.annotate("",xy=end,xytext=(x,y),annotation_clip=False,
                arrowprops={"arrowstyle":"-|>","color":color,"linewidth":1.9,
                            "linestyle":style,"mutation_scale":12,"shrinkA":0,"shrinkB":0})
            artist.arrow_patch.set_path_effects([patheffects.Stroke(linewidth=3.2,foreground="#121212"),patheffects.Normal()])
            txt=overlay.annotate(label,xy=end,xytext=(3,3),textcoords="offset points",color=color,
                                 fontsize=9,fontweight="bold",annotation_clip=False)
            txt.set_path_effects([patheffects.withStroke(linewidth=2,foreground="#121212")])
        overlay.plot(x,y,marker="+",color="white",markersize=7,markeredgewidth=1.5)
        # Raw head/tail control markers only when the source coordinates fall in
        # the same assumed crop window; no inferred flip or chosen registration.
        if meta["anchor_source_offset"]:
            for label,keys,marker in (("head",("sar_head_x","sar_head_y"),"o"),
                                      ("tail",("sar_tail_x","sar_tail_y"),"s")):
                hx,hy=[geo.number(row.get(k)) for k in keys]
                if hx is not None and hy is not None:
                    hx-=meta["source_x0"];hy-=meta["source_y0"]
                    if 0<=hx<w and 0<=hy<h:
                        overlay.plot(hx,hy,marker=marker,mfc="none",mec=COLORS["manual"],ms=7,mew=1.4)
        overlay.set_title("Candidate vectors (assumed axes)" if registered else "UNVERIFIED overlay hypothesis",fontsize=10,
                          color="#a44900" if not registered else "#222222")
        # Short angular values printed directly over the image, with a black backing.
        overlay.text(.02,.02,"  ".join(f"{k} {fmt(v)}" for k,v in
            (("N",meta["north_image_deg"]),("H",meta["heading_image_deg"]),("C",meta["course_image_deg"]),
             ("M",meta["manual_image_deg"]))),transform=overlay.transAxes,fontsize=7,color="white",
            bbox={"facecolor":"black","alpha":.75,"edgecolor":"none","pad":2})
        info.set_axis_off()
        ytext=.98
        def line(text,color="#222222",size=9.3,step=.039):
            nonlocal ytext
            info.text(0,ytext,text,transform=info.transAxes,va="top",fontsize=size,color=color)
            ytext-=step
        line(f"{meta['product_code']} {meta['polarization_code']} | {meta['polarization']} | {meta['orbit_pass']}",size=10.5)
        line(f"{meta['representation']} | {meta['format']} | {w} × {h} px | {meta['source_dataset']}",size=8.6)
        line(f"{meta['split'].upper()} | {meta['geometry_status']} | #{meta['sample_number']:04d}")
        line(meta["geometry_basis"],color="#a44900" if not registered else "#16713b")
        line(meta["anchor_basis"],size=8.1)
        line(f"Image up: 0° | North: {fmt(meta['north_image_deg'])}")
        line(f"Heading: {fmt(meta['heading_true_deg'])} true → {fmt(meta['heading_image_deg'])} image",color="#16713b")
        line(f"Course: {fmt(meta['course_true_deg'])} true → {fmt(meta['course_image_deg'])} image",color="#a45c00")
        line(f"Manual bow: {fmt(meta['manual_image_deg'])} image",color="#a31f86")
        line(f"Proposed M*: {fmt(meta.get('manual_proposed_deg'))} | {meta['orientation_status']}",color="#8c6900",size=8.5)
        line(f"H/C/M eligible: {meta.get('flag_heading_eligible')}/{meta.get('flag_course_eligible')}/{meta.get('flag_manual_orientation_eligible')}",size=8)
        line(f"Hypothetical M*: {fmt(meta.get('manual_hypothetical_deg'))} | AIS–SAR: {meta.get('ais_sar_time_offset_sec')} s",size=8)
        line(f"Crop registration: {meta['crop_status']}",size=8.0)
        line(f"Course − heading: {fmt(meta['course_minus_heading_true_deg'])} true / {fmt(meta['course_minus_heading_image_deg'])} image")
        line(f"H − M: {fmt(meta['heading_minus_manual_signed_deg'])} | axial error: {fmt(meta['heading_manual_axial_error_deg'])}")
        line(f"Error if H + 180°: {fmt(meta['heading_plus_180_error_deg'])}")
        line(f"(True H + N) mod 360: {fmt(meta['naive_heading_plus_north_deg'])}")
        line(f"Jacobian H − naive H: {fmt(meta['jacobian_minus_naive_heading_deg'])}")
        line(f"Raw XML North_Direction: {fmt(meta['author_north_direction_deg'])}; Chip_Direction: {fmt(meta['author_chip_direction_deg'])}",size=8.1)
        line(f"Speed: {fmt(meta['speed_knots'],' knots')} | residual: {fmt(meta['target_error_px'],' px')}"+(" | stationary" if meta["speed_knots"]==0 else ""),size=8.5)
        line(meta["normalization"],size=8.0)
        line(f"Grid: {fmt(meta['grid_step_m'],' m')} | {meta['grid_basis']}",size=8.0)
        line(f"H=180°: M {fmt(meta['manual_relative_image_heading_180_deg'])} | C {fmt(meta['course_relative_image_heading_180_deg'])}",size=8.0)
    fig.savefig(path,dpi=180,facecolor="white")
    fig.clear()


def render_ground_preview(items,path):
    """Illustrate flat-surface pixel aspect, not a geocoded/resampled data product."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=Figure(figsize=(13,4.5*len(items)+.7),layout="constrained")
    FigureCanvasAgg(fig)
    axes=fig.subplots(len(items),2,squeeze=False)
    fig.suptitle("SLC — Native Raster vs Approximate Flat-Sea Ground Geometry\n"
                 "Display aspect only; no north-up rotation, orthorectification or new training image")
    for (a,m,spacing,slant),(left,right) in zip(items,axes):
        h,w=a.shape[:2];r,az=spacing
        left.imshow(a,cmap="gray",vmin=0,vmax=1,origin="upper",interpolation="nearest",aspect="equal")
        left.set_title(f"#{m['sample_number']:04d} — Native equal-pixel display\n{slant:.2f} m slant range × {az:.2f} m azimuth")
        left.set_xlabel("Native range pixels");left.set_ylabel("Native azimuth pixels")
        right.imshow(a,cmap="gray",vmin=0,vmax=1,origin="upper",interpolation="nearest",aspect="equal",
                     extent=(-.5*r,(w-.5)*r,(h-.5)*az,-.5*az))
        right.set_title(f"Flat-sea projected sampling hypothesis\n{r:.2f} m ground range × {az:.2f} m azimuth")
        right.set_xlabel("Approximate ground range (m)");right.set_ylabel("Azimuth (m)")
    fig.savefig(path,dpi=180,facecolor="white");fig.clear()


def create_review(root,input_dir,geometry_dir,*,split="train",seed=42,per_stratum=1,
                  candidates_only=False,per_page=2,grid_m=100.,slc_ground_preview=False,review_mode="all"):
    import matplotlib
    import pyarrow.parquet as pq
    from . import metric_grid, angular_analysis, orientation_enhancements as oe
    root=Path(root);input_dir=Path(input_dir);geometry_dir=Path(geometry_dir)
    require(split in ("train","test","both","all"),"Unknown review partition")
    require(review_mode in ("all","aligned","reversed","quarantine"),"Unknown review mode")
    require(1<=per_page<=2 and 1<=per_stratum<=20,"Review size outside supported limits")
    require(math.isfinite(grid_m) and grid_m>0,"Grid spacing must be positive")
    inp=verify_manifest(input_dir,INPUT_SCHEMA)
    gm=verify_manifest(geometry_dir,geo.SCHEMA)
    require(gm["candidate_only"] is True and gm["identity"]["input_identity_sha256"]==inp["identity_sha256"]
            and gm["identity"]["input_manifest_sha256"]==sha256_file(input_dir/"manifest.json"),
            "Geometry and split input lineage differ")
    identity={"schema":SCHEMA,"version":VERSION,"split":split,"seed":seed,"per_stratum":per_stratum,
              "candidates_only":candidates_only,"per_page":per_page,"stratum_fields":list(STRATUM_FIELDS),
              "grid_m":grid_m,"slc_ground_preview":slc_ground_preview,"review_mode":review_mode,
              "adjudication_sha256":sha256_file(Path(oe.__file__)),
              "grid_helper_sha256":sha256_file(Path(metric_grid.__file__)),
              "angle_helper_sha256":sha256_file(Path(angular_analysis.__file__)),
              "input_manifest_sha256":sha256_file(input_dir/"manifest.json"),
              "geometry_manifest_sha256":sha256_file(geometry_dir/"manifest.json"),
              "generator_sha256":sha256_file(Path(__file__)),"report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),"numpy_version":np.__version__,
              "matplotlib_version":matplotlib.__version__,"pandas_version":pd.__version__,
              "tifffile_version":tifffile.__version__,"pillow_version":Image.__version__}
    parent=root/"reports/geometry_review"/("v"+VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA);print("Existing visual review:",dest.resolve(),flush=True);return dest
    geom_rows=pq.read_table(geometry_dir/"geometry_candidates.parquet").to_pylist()
    geom={g["observation_id"]:plain(g) for g in geom_rows}
    require(len(geom)==len(geom_rows),"Duplicate geometry observations")
    parts=("train","test") if split=="both" else (split,)
    rows=[]
    for part in parts:
        df,_=read_partition(input_dir,part)
        rows.extend(plain(row) for row in df.to_dict("records"))
    require(all(r["observation_id"] in geom and geom[r["observation_id"]]["split"]==r["split"]
                and geom[r["observation_id"]]["scene_id"]==r["scene_id"] for r in rows),
            "Geometry observation linkage differs")
    groups=strata(rows,geom,candidates_only=candidates_only,review_mode=review_mode)
    selected,counts=stratified_sample(groups,seed,per_stratum)
    require(bool(selected),"No eligible images for the selected review")
    print(f"Selected {len(selected)} images across {len(groups)} populated strata",flush=True)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as temp:
        stage=Path(temp)/"review";stage.mkdir()
        index=[];page=[];failures=[];pages=0;preview_count=0;preview_pages=0;preview=[]
        for n,(key,row,image,g) in enumerate(progress(selected,desc="Rendering geometry review"),1):
            b,c=image["benchmark"],image["characterization"]
            p=resolve_image_path(image["path"],root/"dataset")
            raw=p.read_bytes()
            require(hashlib.sha256(raw).hexdigest()==b["file_sha256"],"Selected image hash differs")
            try:
                display,note=decode_display(raw,c["image_format"],b["image_representation"])
                h,w=display.shape[:2]
                require((w,h)==(c["image_width_px"],c["image_height_px"]),"Decoded dimensions differ from characterization")
            except (ValueError,OSError,RuntimeError,NotImplementedError) as exc:
                failures.append({"sample_number":n,"image_id":image["image_id"],"reason":str(exc)})
                continue
            x,y,origin,offset,xy0=anchor(row,image,w,h)
            meta={**dict(zip(STRATUM_FIELDS,key)),**bearings(row,g),"sample_number":n,
                  "observation_id":row["observation_id"],"image_id":image["image_id"],"image_path":image["path"],
                  "image_sha256":b["file_sha256"],"scene_id":row["scene_id"],"split":row["split"],
                  "geometry_status":g["status"],"anchor_x_px":x,"anchor_y_px":y,"anchor_basis":origin,
                  "anchor_source_offset":offset,"source_x0":xy0[0] if xy0 else None,"source_y0":xy0[1] if xy0 else None,
                  "width_px":w,"height_px":h,"normalization":note,"page":f"geometry_review_{pages+1:03d}.png"}
            crop=oe.crop_diagnostic(row,image,w,h)
            # Exact absolute source-center mapping is not required for scale.
            # Native representation and known matching source patch dimensions
            # provide a conditional nominal sampling basis, not georegistration.
            geom_info=image.get("geometry") or {}
            nominal_supported=(b["image_representation"]!="Standalone_Uint8" and
                               geom_info.get("flag_patch_shape_match") is True)
            label=oe.adjudicate(row,g)
            if row.get("orientation_record"):
                # Historical products predate the new primary-status ordering.
                for k in ("manual_reversal_proposed","manual_proposed_deg"):
                    require(label[k]==row["orientation_record"][k],"Upstream orientation candidate differs from review")
            meta.update({"crop_status":crop,"orientation_status":label["orientation_status"],
                         "manual_proposed_deg":label["manual_proposed_deg"],
                         **{k:label[k] for k in ("flag_heading_eligible","flag_course_eligible","flag_manual_orientation_eligible","manual_hypothetical_deg","manual_reference","heading_omission_reason","course_omission_reason","manual_omission_reason")},
                         "manual_reversal_proposed":label["manual_reversal_proposed"],
                         "heading_manual_proposed_error_deg":label["heading_manual_proposed_error_deg"],
                         "flag_directional_vqa_eligible":False,
                         **{k:geo.number(row.get(k)) for k in oe.CROP_FIELDS}})
            meta.update(metric_grid.grid_info(row,g,w,h,x,y,offset,grid_m,nominal_supported=nominal_supported))
            meta.update({"manual_relative_image_heading_180_deg":angular_analysis.normalized(meta["manual_image_deg"],meta["heading_image_deg"]),
                         "course_relative_image_heading_180_deg":angular_analysis.normalized(meta["course_image_deg"],meta["heading_image_deg"]),
                         "heading_manual_bucket":angular_analysis.bucket(meta["heading_minus_manual_signed_deg"]),
                         "course_heading_true_bucket":angular_analysis.bucket(meta["course_minus_heading_true_deg"]),
                         "ais_navigation_status_code":geo.number(row.get("ais_navigation_status_code")),
                         "ais_sar_time_offset_sec":geo.number(row.get("derived_ais_sar_time_offset_sec"))})
            page.append((display,meta,row,image));index.append(meta)
            if slc_ground_preview and row.get("product_type")=="SLC" and (offset or nominal_supported):
                spacing=geo.sampling(row)
                if spacing is not None:
                    meta["slc_ground_preview_page"]=f"slc_ground_preview_{preview_pages+1:03d}.png"
                    preview.append((display,meta,spacing,geo.number(row.get("range_pixel_spacing_m"))))
                    preview_count+=1
                    if len(preview)==per_page:
                        preview_pages+=1
                        render_ground_preview(preview,stage/f"slc_ground_preview_{preview_pages:03d}.png")
                        preview=[]
            if len(page)==per_page:
                pages+=1;render_page(page,stage/f"geometry_review_{pages:03d}.png");page=[]
        if page:
            pages+=1;render_page(page,stage/f"geometry_review_{pages:03d}.png")
        if preview:
            preview_pages+=1;render_ground_preview(preview,stage/f"slc_ground_preview_{preview_pages:03d}.png")
        require(bool(index),"No review images rendered")
        require(len(index)+len(failures)==len(selected),"Review accounting mismatch")
        for k in counts:
            k["rendered_images"]=sum(all(row[f]==k[f] for f in STRATUM_FIELDS) for row in index)
        pd.DataFrame(index).to_csv(stage/"review_index.csv",index=False)
        pd.DataFrame(counts).to_csv(stage/"strata_coverage.csv",index=False)
        write_json(stage/"render_failures.json",failures)
        write_json(stage/"summary.json",{"selected_images":len(selected),"rendered_images":len(index),
                   "render_failures":len(failures),"pages":pages,"populated_strata":len(groups),
                   "strata_with_rendered_images":sum(k["rendered_images"]>0 for k in counts),
                   "grid_images":sum(m["grid_j"] is not None for m in index),
                   "slc_ground_preview_images":preview_count,"slc_ground_preview_pages":preview_pages,
                   "candidate_only":True,"review_not_label_acceptance":True})
        for path in stage.glob("*.png"):
            with Image.open(path) as im: im.verify()
        from .report_guidance import write_report_guide
        write_report_guide(stage,"review",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
                   "files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    print(f"Rendered {len(index)}/{len(selected)} images in {pages} PNGs; {len(failures)} display failures.",flush=True)
    print("Visual review directory:",dest.resolve(),flush=True)
    return dest
