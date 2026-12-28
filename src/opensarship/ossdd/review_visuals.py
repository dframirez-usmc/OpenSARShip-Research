"""Local review figures. Display-only scaling; never resample or replace native data."""
from collections import Counter
import hashlib
from io import BytesIO

from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.patches import Polygon, Rectangle
import numpy as np
import tifffile

from ..split_exports import require
from . import geometry

FIGURES=("coverage.png","geometry_distributions.png","annotation_agreement.png")
COLORS=("#246b89","#e49d37","#539b78","#a95770","#7d7caa","#9a9a9a","#b7a067","#3a9ca7")


def figure(rows,cols,size):
    fig=Figure(figsize=size,layout="constrained",facecolor="white")
    FigureCanvasAgg(fig)
    return fig,fig.subplots(rows,cols,squeeze=False)


def save(fig,path):
    fig.savefig(path,dpi=130,metadata={"Software":"OpenSARShip-Research"})
    fig.clear()


def stack(ax,rows,field,title):
    splits=sorted({r["source_split"] or "missing" for r in rows})
    values=sorted({str(r[field]) for r in rows})
    total=Counter(r["source_split"] or "missing" for r in rows)
    grouped=Counter((r["source_split"] or "missing",str(r[field])) for r in rows)
    bottom=np.zeros(len(splits))
    for i,value in enumerate(values):
        heights=np.array([100*grouped[s,value]/total[s] for s in splits])
        ax.bar(splits,heights,bottom=bottom,color=COLORS[i%len(COLORS)],label=value.replace("_"," "))
        bottom+=heights
    ax.set(title=title,ylabel="Percent of split",ylim=(0,100))
    if values:
        ax.legend(fontsize=7,loc="upper center",bbox_to_anchor=(0.5,-.13),ncols=1)


def hist(ax,values,title,label,*,log=False,angle=False):
    a=np.asarray([x for x in values if x is not None and np.isfinite(x)],dtype=float)
    if log:
        a=a[a>0]
    if a.size:
        if angle:
            bins=np.linspace(0,180,19)
        elif log:
            lo,hi=float(a.min()),float(a.max())
            bins=np.geomspace(lo,hi,35) if hi>lo else np.geomspace(lo/1.05,hi*1.05,3)
        else:
            bins=35
        ax.hist(a,bins=bins,weights=np.full(a.size,100/a.size),color=COLORS[0],edgecolor="white",linewidth=.3)
        if log:
            ax.set_xscale("log")
        if angle:
            ax.set_xlim(0,180)
    else:
        ax.text(.5,.5,"No eligible evidence",transform=ax.transAxes,ha="center",va="center")
    ax.set(title=f"{title} (n={a.size:,})",xlabel=label,ylabel="Percent of values")
    ax.grid(axis="y",alpha=.18)


def render_aggregates(stage,tables,data):
    p=tables["patch_review"].to_pylist()
    d=tables["detection_review"].to_pylist()
    fig,axes=figure(1,3,(15,6))
    stack(axes[0,0],p,"source_product_status","Patch product-name hypotheses")
    stack(axes[0,1],p,"association_status","Patch registration search status")
    stack(axes[0,2],d,"pair_status","Annotation envelope review status")
    fig.suptitle("Source-split diagnostic coverage — not vessel identity")
    save(fig,stage/"coverage.png")
    rbb=[r for r in data["measurements"].values() if r["annotation_kind"]=="rbb" and
         r["measurement_status"]=="image_space_candidate"]
    fig,axes=figure(2,2,(10.5,7.6))
    for ax,field,title,label,log,angle in zip(axes.ravel(),
            ("major_px","minor_px","aspect_ratio","axial_angle_image_deg"),
            ("Major side","Minor side","Aspect ratio","Image axial orientation"),
            ("Pixels (log scale)","Pixels (log scale)","Major / minor (log scale)","Degrees clockwise from +x"),
            (True,True,True,False),(False,False,False,True)):
        hist(ax,[r[field] for r in rbb],title,label,log=log,angle=angle)
    fig.suptitle("Unflagged RBB annotation-space candidates — not calibrated vessel sizes")
    save(fig,stage/"geometry_distributions.png")
    unique=[r for r in data["edges"] if r["status"]=="unique_review_candidate"]
    fig,axes=figure(2,2,(10.5,7.6))
    hist(axes[0,0],[r["iou"] for r in unique],"Envelope IoU","Intersection / union")
    axes[0,0].set_xlim(0,1)
    hist(axes[0,1],[r["center_distance_px"] for r in unique],"Geometric center distance","Pixels")
    hist(axes[1,0],[r["aabb_minus_envelope_x_px"] for r in unique],"Horizontal extent difference","AABB − RBB envelope (px)")
    hist(axes[1,1],[r["aabb_minus_envelope_y_px"] for r in unique],"Vertical extent difference","AABB − RBB envelope (px)")
    fig.suptitle("Mutual unique unflagged review pairs — same source, not independent ground truth")
    save(fig,stage/"annotation_agreement.png")


def native_image(path,sha,raster):
    # Read and verify the same bytes actually decoded, not a later file version.
    raw=path.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==sha,"OSSDD overlay source bytes differ")
    try:
        with tifffile.TiffFile(BytesIO(raw)) as f:
            if len(f.pages)!=1 or len(f.pages[0].shape)!=2 or np.prod(f.pages[0].shape)>16_000_000:
                return None,"Unsupported native raster layout"
            array=f.pages[0].asarray()
    except (ValueError,OSError,RuntimeError,NotImplementedError):
        return None,"Native raster could not be decoded"
    if array.shape!=(raster["height_px"],raster["width_px"]) or array.dtype.kind not in "uif":
        return None,"Decoded shape/type differs from expected 2D raster"
    return array,None


def draw_boxes(ax,rows):
    for d in rows:
        c=d["coordinates"]
        if d["annotation_kind"]=="aabb":
            x,y,x1,y1=c
            if x1<=x or y1<=y:
                continue
            color="#ffb745"
            ax.add_patch(Rectangle((x,y),x1-x,y1-y,fill=False,edgecolor=color,linewidth=.85))
        else:
            hull=geometry.convex_four(list(zip(c[::2],c[1::2])))
            if hull is None:
                continue
            color="#4de4ff"
            ax.add_patch(Polygon(hull,closed=True,fill=False,edgecolor=color,linewidth=.85))
        if d["center_x"] is not None and d["center_y"] is not None:
            ax.plot(d["center_x"],d["center_y"],marker="+",color=color,markersize=4,linewidth=.65)


def draw_overlay(stage,s,data,checked):
    pid=s["patch_id"];p=data["patches"][pid]
    by_role={r["role"]:r for r in data["rasters"].values() if r["patch_id"]==pid}
    file_map=dict(zip(s["source_file_ids"],s["source_sha256"]))
    fig,axes=figure(1,3,(13.5,5))
    for ax,role in zip(axes.ravel(),("vv","vh","mask")):
        ax.set_title(role.upper())
        r=by_role.get(role)
        if r is None:
            ax.text(.5,.5,"Missing source raster",ha="center",va="center",transform=ax.transAxes);ax.axis("off")
            continue
        im,why=native_image(checked[r["file_id"]],file_map[r["file_id"]],r)
        if im is None:
            ax.text(.5,.5,why,ha="center",va="center",wrap=True,transform=ax.transAxes);ax.axis("off")
            continue
        finite=im[np.isfinite(im)]
        if not finite.size:
            ax.text(.5,.5,"No finite native values",ha="center",va="center",transform=ax.transAxes);ax.axis("off")
            continue
        lo,hi=np.percentile(finite,[1,99]) if role!="mask" else (finite.min(),finite.max())
        if lo==hi:
            lo,hi=float(finite.min()),float(finite.max())
        if lo==hi:
            hi=float(lo)+1
        ax.imshow(im,cmap="gray",origin="upper",vmin=lo,vmax=hi,interpolation="nearest")
        if role!="mask":
            if p["pair_shape_agrees"]:
                draw_boxes(ax,data["detections"][pid])
            else:
                ax.set_title(role.upper()+" — boxes withheld (shape unresolved)")
        else:
            ax.set_title("Source mask — not hull truth")
        h,w=im.shape;ax.set_xlim(-.5,w-.5);ax.set_ylim(h-.5,-.5)
        ax.set_aspect("equal");ax.set_xlabel("Source x (px)");ax.set_ylabel("Source y (px)")
    fig.suptitle(f"{s['patch_key']} | {s['source_split']} | {s['reason'].replace('_',' ')}\n"
                 "Orange: AABB • Cyan: RBB • Cross: source center • display stretch only; no geographic alignment")
    save(fig,stage/s["overlay_file"])


def render(stage,tables,summary,data,checked):
    render_aggregates(stage,tables,data)
    selection=tables["overlay_selection"].to_pylist()
    from ..runtime import progress
    for s in progress(selection,desc="Render selected OSSDD review overlays"):
        draw_overlay(stage,s,data,checked)
    lines=["# OSSDD v0.21.8 analytical review","",
           "This report uses exact manifest-bound artifacts. Image-space agreement is not an independent truth label, source-scene identity or physical vessel measurement.","",
           "## Coverage and geometric agreement","",
           "| Metric | Count |","| --- | ---: |"]
    for key in ("patches","detections","rasters","patch_count_warning","patch_aabb_rbb_count_disagreement",
                "positive_overlap_edges","unique_review_pairs","flagged_review_pairs","unique_pairs_different_source_index",
                "registration_pilot_selected","registration_searched_patches","registration_candidates","cross_split_prefixes","cross_split_sar_byte_duplicate_groups",
                "cross_split_mask_byte_duplicate_groups","verified_metric_comparisons","overlay_examples"):
        lines.append(f"| {key.replace('_',' ')} | {summary[key]:,} |")
    lines.extend(["","AABB vs RBB-envelope IoU uses continuous coordinate extents, all positive overlaps, mutual best IoU ≥0.5 and margin ≥0.1. Flagged pairs are retained separately. Source instance indices are not pairing keys.","",
                  "Prefix overlap is a coarse product-hypothesis warning, not a verified scene or vessel leak. Exact SHA-256 duplicate groups are byte duplicates only; mask duplicates are separated from SAR duplicates. Existing splits are untouched.","",
                  "Verified metric/AIS/MT comparison is withheld: no accepted observation correspondence or calibrated grid.","",
                  "## Figures",""])
    for filename,title in zip(FIGURES,("Coverage by split","Unflagged RBB dimensions and orientation","Unique unflagged envelope agreement")):
        lines.extend([f"### {title}",f"![{title}]({filename})",""])
    lines.extend(["## Selected native overlays","","Deterministic diagnostic examples, not a representative sample. Each displayed source raster is byte-verified; SAR display stretch uses finite 1st/99th percentiles. Bounds clip display only. No mask-to-SAR registration or hull assumption.",""])
    for s in selection:
        lines.extend([f"### {s['patch_key']} — {s['source_split']} — {s['reason']}",f"![Native example]({s['overlay_file']})",""])
    lines.extend(["## Typed review tables",""])
    from .review import CSV_RELATIONS
    for name in tables:
        csv_link=f" | [{name}.csv]({name}.csv)" if name in CSV_RELATIONS else ""
        lines.append(f"- [{name}.parquet]({name}.parquet): {tables[name].num_rows:,} rows"+csv_link)
    (stage/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
