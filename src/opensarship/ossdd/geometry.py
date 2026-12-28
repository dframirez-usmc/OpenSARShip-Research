"""OSSDD image-space measurement evidence; no accepted vessel dimensions.

Each original annotation receives exactly one row. Coordinates are treated
as continuous annotation coordinates in an image x-right/y-down frame;
no inclusive-pixel correction, clipping, hull inference or AABB/RBB pairing.
"""
from collections import Counter
import math
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from .. import acquisition as acq
from ..runtime import progress
from ..split_exports import digest, read_json, require, verify_manifest, write_json
from . import acquisition as source, vtor as ov

SCHEMA = "opensarship-ossdd-box-geometry-v1"
FAMILY = ov.FAMILY + ("geometry",)
POLICY = dict(coordinate_rounding_sensitivity_px=0.5,
              uncertainty="conditional coordinate perturbation, not a confidence interval",
              rectangle_check="opposite vectors and orthogonality within conditional rounding bounds",
              x_axis="right", y_axis="down", axial_angle="clockwise from +x modulo 180 degrees",
              aabb="coordinate extents only; no inferred vessel major axis",
              metric="user-supplied square spacing nominal only; verified metric fields always null")
S, F, I, B = pa.string(), pa.float64(), pa.int64(), pa.bool_()
SPEC = pa.schema([
    ("detection_id",S),("patch_id",S),("annotation_file_id",S),("annotation_kind",S),
    ("source_line",I),("instance_index",I),("source_split",S),("patch_complete",B),
    ("pair_shape_agrees",B),("source_geometry_flags",pa.list_(S)),("quality_flags",pa.list_(S)),
    ("shape_status",S),("measurement_status",S),("axis_status",S),
    ("extent_x_px",F),("extent_y_px",F),("area_px2",F),
    ("derived_center_x_px",F),("derived_center_y_px",F),("source_center_residual_px",F),
    ("opposite_side_a_mean_px",F),("opposite_side_b_mean_px",F),
    ("opposite_vector_error_a_px",F),("opposite_vector_error_b_px",F),("orthogonality_error_deg",F),
    ("major_px",F),("minor_px",F),("aspect_ratio",F),("axial_angle_image_deg",F),
    ("extent_x_sensitivity_px",F),("extent_y_sensitivity_px",F),
    ("dimension_sensitivity_px",F),("major_lower_px",F),("major_upper_px",F),
    ("minor_lower_px",F),("minor_upper_px",F),("aspect_lower",F),("aspect_upper",F),
    ("axis_sensitivity_deg",F),("nominal_spacing_m_per_px",F),("nominal_major_m",F),("nominal_minor_m",F),
    ("verified_major_m",F),("verified_minor_m",F),("metric_status",S),
])


def sub(a,b):
    return a[0]-b[0],a[1]-b[1]


def cross(a,b):
    return a[0]*b[1]-a[1]*b[0]


def norm(a):
    return math.hypot(*a)


def convex_four(points):
    """Monotonic hull; reject repeats, collinearity, and interior vertices."""
    pts=sorted(set(points))
    if len(pts)!=4:
        return None
    def half(seq):
        result=[]
        for p in seq:
            while len(result)>1 and cross(sub(result[-1],result[-2]),sub(p,result[-1]))<=0:
                result.pop()
            result.append(p)
        return result
    hull=half(pts)[:-1]+half(reversed(pts))[:-1]
    return hull if len(hull)==4 else None


def angle_bound(length,delta):
    return math.degrees(math.asin(min(1.,delta/length))) if length>0 else 90.


def measure(detection, patch, nominal_spacing=None):
    """Measure annotation-space dimensions, retaining flagged/unresolved rows."""
    kind=detection["annotation_kind"]
    flags=list(detection["geometry_flags"])
    row=dict(detection_id=detection["detection_id"],patch_id=detection["patch_id"],
             annotation_file_id=detection["file_id"],annotation_kind=kind,
             source_line=detection["source_line"],instance_index=detection["instance_index"],
             source_split=patch["source_split"],patch_complete=patch["complete"],
             pair_shape_agrees=patch["pair_shape_agrees"],source_geometry_flags=flags,
             quality_flags=[],shape_status="invalid_geometry",measurement_status="invalid_geometry",
             axis_status="not_applicable_aabb" if kind=="aabb" else "unresolved_geometry",
             metric_status="not_verified",nominal_spacing_m_per_px=nominal_spacing)
    q=row["quality_flags"]
    if not patch["complete"]:
        q.append("incomplete_source_patch")
    if not patch["pair_shape_agrees"]:
        q.append("paired_raster_shape_unverified")
    if flags:
        q.append("source_geometry_flagged")
    c=detection["coordinates"]
    require(kind in ("aabb","rbb") and len(c)==(4 if kind=="aabb" else 8) and
            all(math.isfinite(v) for v in c),"Unexpected verified annotation geometry")
    points=list(zip(c[::2],c[1::2]))
    delta=2*POLICY["coordinate_rounding_sensitivity_px"]
    if kind=="aabb":
        x0,y0,x1,y1=c
        if x1<=x0 or y1<=y0:
            q.append("nonpositive_extent")
            return row
        row.update(shape_status="aabb_extent",extent_x_px=x1-x0,extent_y_px=y1-y0,
                   area_px2=(x1-x0)*(y1-y0),derived_center_x_px=(x0+x1)/2,
                   derived_center_y_px=(y0+y1)/2,extent_x_sensitivity_px=delta,
                   extent_y_sensitivity_px=delta)
    else:
        hull=convex_four(points)
        if hull is None:
            q.append("not_strict_convex_quadrilateral")
            return row
        # The unordered source corner set is preserved in the source table;
        # only this derived evaluation uses convex cyclic ordering.
        org=hull[0]
        p=[sub(v,org) for v in hull]
        e=[sub(hull[(i+1)%4],hull[i]) for i in range(4)]
        lengths=[norm(v) for v in e]
        a,b=(lengths[0]+lengths[2])/2,(lengths[1]+lengths[3])/2
        va,vb=tuple(v/2 for v in sub(e[0],e[2])),tuple(v/2 for v in sub(e[1],e[3]))
        na,nb=norm(va),norm(vb)
        error_a,error_b=norm((e[0][0]+e[2][0],e[0][1]+e[2][1])),norm((e[1][0]+e[3][0],e[1][1]+e[3][1]))
        orth=abs(90.-math.degrees(math.acos(max(-1.,min(1.,(va[0]*vb[0]+va[1]*vb[1])/(na*nb)))))) if na and nb else 90.
        bound=delta*math.sqrt(2)
        row.update(shape_status="convex_quadrilateral",extent_x_px=max(x for x,y in hull)-min(x for x,y in hull),
                   extent_y_px=max(y for x,y in hull)-min(y for x,y in hull),
                   area_px2=abs(sum(cross(p[i],p[(i+1)%4]) for i in range(4)))/2,
                   derived_center_x_px=sum(x for x,y in hull)/4,derived_center_y_px=sum(y for x,y in hull)/4,
                   extent_x_sensitivity_px=delta,extent_y_sensitivity_px=delta,
                   opposite_side_a_mean_px=a,opposite_side_b_mean_px=b,
                   opposite_vector_error_a_px=error_a,opposite_vector_error_b_px=error_b,
                   orthogonality_error_deg=orth)
        # Opposite-vector closure and orthogonality are tested against a
        # declared +/-0.5 px coordinate perturbation, not a fitted noise model.
        rectangle=(error_a<=2*bound+1e-9 and error_b<=2*bound+1e-9 and
                   orth<=angle_bound(na,bound)+angle_bound(nb,bound)+1e-9)
        if not rectangle:
            q.append("rectangle_consistency_failed")
            row["measurement_status"]="quadrilateral_diagnostic"
        else:
            major,minor=max(a,b),min(a,b)
            row.update(shape_status="rectangle_like",major_px=major,minor_px=minor,
                       aspect_ratio=major/minor,dimension_sensitivity_px=bound,
                       major_lower_px=max(0.,major-bound),major_upper_px=major+bound,
                       minor_lower_px=max(0.,minor-bound),minor_upper_px=minor+bound,
                       aspect_lower=max(1.,(major-bound)/(minor+bound)),
                       aspect_upper=(major+bound)/(minor-bound) if minor>bound else None)
            if minor<=bound:
                q.append("minor_extent_within_rounding_sensitivity")
            if major-minor<=2*bound:
                row["axis_status"]="ambiguous_near_square"
            else:
                v=va if a>=b else vb
                length=norm(v)
                if length>bound:
                    row["axis_status"]="image_axis_candidate"
                    row["axial_angle_image_deg"]=math.degrees(math.atan2(v[1],v[0]))%180
                    row["axis_sensitivity_deg"]=angle_bound(length,bound)
    if detection["center_x"] is not None and detection["center_y"] is not None:
        row["source_center_residual_px"]=math.hypot(detection["center_x"]-row["derived_center_x_px"],
                                                   detection["center_y"]-row["derived_center_y_px"])
        if row["source_center_residual_px"]>math.sqrt(2)*delta+1e-9:
            q.append("source_center_disagrees_under_rounding_assumption")
    if row["shape_status"] in ("rectangle_like","aabb_extent"):
        row["measurement_status"]="flagged_candidate" if q else "image_space_candidate"
    if nominal_spacing is not None and row["shape_status"]=="rectangle_like" and not q:
        row.update(nominal_major_m=row["major_px"]*nominal_spacing,nominal_minor_m=row["minor_px"]*nominal_spacing,
                   metric_status="nominal_square_spacing_only")
    return row


def derive(component, nominal_spacing=None):
    patches=ov.indexed(component.read("patches").to_pylist(),"patch_id")
    detections=component.read("detections").to_pylist()
    rows=[measure(d,patches[d["patch_id"]],nominal_spacing)
          for d in progress(detections,desc="Measure OSSDD box geometry")]
    require(len(rows)==len({r["detection_id"] for r in rows})==len(detections),"Detection geometry coverage differs")
    rows.sort(key=lambda r:r["detection_id"])
    by_kind={k:dict(Counter(r["measurement_status"] for r in rows if r["annotation_kind"]==k))
             for k in ("aabb","rbb")}
    metrics=dict(detections=len(rows),detections_by_kind=dict(Counter(r["annotation_kind"] for r in rows)),
                 measurement_status=by_kind,shape_status=dict(Counter(r["shape_status"] for r in rows)),
                 axis_status=dict(Counter(r["axis_status"] for r in rows)),
                 quality_flags=dict(Counter(f for r in rows for f in r["quality_flags"])),
                 rbb_dimensions=sum(r.get("major_px") is not None for r in rows),
                 rbb_unflagged_dimensions=sum(r.get("major_px") is not None and not r["quality_flags"] for r in rows),
                 rbb_axial_candidates=sum(r.get("axial_angle_image_deg") is not None for r in rows),
                 rbb_unflagged_axial_candidates=sum(r.get("axial_angle_image_deg") is not None and not r["quality_flags"] for r in rows),
                 nominal_metric_candidates=sum(r.get("nominal_major_m") is not None for r in rows),
                 verified_metric_measurements=0,accepted_vessel_labels=0,
                 scope="Independent native annotation-space geometry; no unique-vessel, directed heading, hull or calibrated metric inference.")
    return pa.Table.from_pylist(rows,schema=SPEC),metrics


def build(root, component_path, *, nominal_spacing=None):
    require(nominal_spacing is None or (type(nominal_spacing) in (float,int) and math.isfinite(nominal_spacing)
            and 0<nominal_spacing<=1_000_000),"Expected positive finite nominal square spacing (metres/pixel)")
    root=acq.filesystem_root(Path(root))
    component=ov.Component(root,component_path)
    bound=ov.ref(root,component.directory)
    ident=dict(schema=SCHEMA,component=bound,policy=POLICY,nominal_spacing_m_per_px=nominal_spacing,
               generator=source.sha256(Path(__file__)))
    parent=source.directory(root,*FAMILY,create=True)
    dest=parent/digest(ident)
    table,metrics=derive(component,nominal_spacing)
    require(ov.ref(root,component.directory)==bound,"Geometry input manifest changed")
    def compare(path):
        m=verify_manifest(path,SCHEMA)
        require(m["identity"]==ident and m["counts"]=={"measurements":len(table)} and
                set(m["files"])=={"measurements.parquet","summary.json"},"Geometry manifest differs")
        require(pq.read_table(path/"measurements.parquet").equals(table),"Geometry replay differs")
        require(read_json(path/"summary.json")==metrics,"Geometry summary differs")
    if dest.exists() or dest.is_symlink():
        acq.check_plain(dest)
        compare(dest)
    else:
        with tempfile.TemporaryDirectory(dir=parent,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name
            stage.mkdir()
            pq.write_table(table,stage/"measurements.parquet",compression="zstd")
            write_json(stage/"summary.json",metrics)
            write_json(stage/"manifest.json",dict(schema=SCHEMA,identity=ident,identity_sha256=dest.name,
                counts={"measurements":len(table)},files={p.name:source.sha256(p) for p in sorted(stage.iterdir())}))
            compare(stage)
            acq.publish_directory(stage,dest)
        compare(dest)
    return dict(metrics=metrics,digests=dict(geometry=source.sha256(dest/"manifest.json"),component=bound["sha256"]),
                local=dict(geometry=acq.ordinary_path(dest)))


class Catalog:
    """Explicit verified measurement evidence, no change to source graph."""
    def __init__(self,root,directory):
        self.root=acq.filesystem_root(Path(root))
        self.directory=ov.owned(self.root,directory,FAMILY,direct=True)
        self.manifest=verify_manifest(self.directory,SCHEMA)
        self.sha=source.sha256(self.directory/"manifest.json")
        bound=self.manifest["identity"]["component"]
        component=ov.owned(self.root,bound["path"],ov.FAMILY+("components",),direct=True)
        require(ov.ref(self.root,component)==bound,"Geometry component manifest differs")
        require(set(self.manifest["files"])=={"measurements.parquet","summary.json"} and
                set(self.manifest["counts"])=={"measurements"},"Geometry relation inventory differs")

    def read(self,*,columns=None,filters=None):
        require(source.sha256(self.directory/"manifest.json")==self.sha,"Geometry manifest changed")
        verify_manifest(self.directory,SCHEMA,only=["measurements.parquet"])
        path=self.directory/"measurements.parquet"
        require(pq.read_schema(path).equals(SPEC) and
                pq.ParquetFile(path).metadata.num_rows==self.manifest["counts"]["measurements"],
                "Geometry relation schema/count differs")
        return pq.read_table(path,columns=columns,filters=filters)
