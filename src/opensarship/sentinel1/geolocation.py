"""Candidate native-GRD pixel-center transforms and bounded SAFE grid interpolation.

No extrapolation, orbit inversion, absolute geolocation accuracy, target-center
inference or label promotion. The previous registration is an immutable parent.
"""
from collections import Counter, defaultdict
from bisect import bisect_right
import math
from pathlib import Path

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..ossdd.vtor import ref
from ..runtime import counted_operation
from ..split_exports import read_json, require
from . import bulk, metadata, registration, snapshots

SCHEMA="opensarship-sentinel1-grd-geolocation-v1"
POLICY="unique independently scored band/channel evidence; exact affine pixel-center transform; rectangular SAFE grid bilinear interior only; model sensitivity not calibrated uncertainty"
TRANSFORM_FIELDS="scene_id:s raster_id:s polarization:s measurement_path:s measurement_sha256:s source_x0:i source_y0:i width_px:i height_px:i orientation:s affine_a:i affine_b:i affine_c:i affine_d:i affine_e:i affine_f:i ncc:f exact_pixel_fraction:f peak_margin:f normalized_rmse:f status:s"
POINT_FIELDS="scene_id:s raster_id:s polarization:s measurement_path:s point_kind:s chip_x:f chip_y:f source_x:f source_y:f latitude:f longitude:f grid_line_low:i grid_line_high:i grid_pixel_low:i grid_pixel_high:i interpolation_sensitivity_m:f status:s"
SPECS={"raster_evidence":"scene_id:s observation_id:s raster_id:s channels:i high_hypotheses:i selected_bands:i status:s",
       "transforms":"observation_id:s native_channel_index:i "+TRANSFORM_FIELDS,
       "coordinates":"observation_id:s native_channel_index:i "+POINT_FIELDS}


def component(root,path,family,schemas,plan):
    """Read only exact, manifest-verified component directories."""
    path=acq.filesystem_path(root/Path(path))
    require(path.parent==directory(root,"enhancements","sentinel1",family),"Use exact Sentinel-1 "+family+" component")
    acq.check_plain(path)
    acq.check_plain(path/"manifest.json")
    schema=read_json(path/"manifest.json")["schema"]
    require(schema in schemas,"Unsupported Sentinel-1 "+family+" schema")
    manifest=snapshots.bulk_verify(path,schema)
    require(manifest["identity"]["parents"]["plan"]==bulk._plan_ref(root,plan),"Component parent plan differs")
    return path,manifest,ref(root,path)


def distance_m(a,b):
    """Spherical separation diagnostic only, not calibrated ground distance."""
    lat1,lon1,lat2,lon2=map(math.radians,(*a,*b))
    h=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 2*6371008.8*math.asin(math.sqrt(min(1,max(0,h))))


class Grid:
    def __init__(self, points, width, height):
        require(width and height,"Missing measurement dimensions")
        knots={}
        for p in points:
            require(p["status"]=="present","Reviewed geolocation knot")
            y,x=p["line"],p["pixel"]
            lat,lon=p["latitude"],p["longitude"]
            require(type(x) is int and type(y) is int and 0<=x<width and 0<=y<height and
                    lat is not None and lon is not None and -90<=lat<=90 and -180<=lon<=180 and (y,x) not in knots,
                    "Invalid or duplicate geolocation knot")
            knots[y,x]=(lat,lon)
        self.ys=sorted({y for y,x in knots})
        self.xs=sorted({x for y,x in knots})
        require(len(self.ys)>=2 and len(self.xs)>=2 and len(knots)==len(self.ys)*len(self.xs),
                "Nonrectangular or insufficient geolocation grid")
        self.knots=knots

    def interpolate(self,x,y):
        if not (math.isfinite(x) and math.isfinite(y) and self.xs[0]<=x<=self.xs[-1] and self.ys[0]<=y<=self.ys[-1]):
            return dict(status="outside_grid_support")
        i=min(bisect_right(self.xs,x)-1,len(self.xs)-2)
        j=min(bisect_right(self.ys,y)-1,len(self.ys)-2)
        x0,x1=self.xs[i:i+2];y0,y1=self.ys[j:j+2]
        a,b,c,d=(self.knots[y0,x0],self.knots[y0,x1],self.knots[y1,x0],self.knots[y1,x1])
        # Unwrap locally relative to the first node; reject a discontinuous cell.
        lon0=a[1]
        points=[(p[0],lon0+(p[1]-lon0+180)%360-180) for p in (a,b,c,d)]
        if max(p[1] for p in points)-min(p[1] for p in points)>=180:
            return dict(status="longitude_cell_discontinuous")
        u,v=(x-x0)/(x1-x0),(y-y0)/(y1-y0)
        weights=((1-u)*(1-v),u*(1-v),(1-u)*v,u*v)
        # Compare the two piecewise planar diagonal alternatives as sensitivity.
        # This is not an estimate of absolute orbit/geolocation accuracy.
        tri1=(1-u,u-v,0,v) if u>=v else (1-v,0,v-u,u)
        tri2=(1-u-v,u,v,0) if u+v<=1 else (0,1-v,1-u,u+v-1)
        def mix(w):
            return (sum(q[0]*t for q,t in zip(points,w)),(sum(q[1]*t for q,t in zip(points,w))+180)%360-180)
        lat,lon=mix(weights)
        return dict(latitude=lat,longitude=lon,grid_line_low=y0,grid_line_high=y1,grid_pixel_low=x0,grid_pixel_high=x1,
                    interpolation_sensitivity_m=max(distance_m((lat,lon),mix(tri1)),distance_m((lat,lon),mix(tri2))),
                    status="grid_interpolation_candidate")


def affine(row):
    x,y,w,h=(row[k] for k in ("source_x0","source_y0","chip_width","chip_height"))
    require(all(type(k) is int for k in (x,y,w,h)) and min(x,y)>=0 and min(w,h)>0,"Invalid registered window")
    orientation=row["orientation"]
    require(orientation in registration.ORIENTATIONS,"Unsupported registration orientation")
    sx=-1 if orientation in ("flip_x","flip_xy") else 1
    sy=-1 if orientation in ("flip_y","flip_xy") else 1
    return dict(affine_a=sx,affine_b=0,affine_c=x+(w-1 if sx<0 else 0),
                affine_d=0,affine_e=sy,affine_f=y+(h-1 if sy<0 else 0))


def source_xy(t,x,y):
    return t["affine_a"]*x+t["affine_b"]*y+t["affine_c"],t["affine_d"]*x+t["affine_e"]*y+t["affine_f"]


def transform(row, m):
    fields={k:row[k] for k in ("scene_id","raster_id","polarization","measurement_path","measurement_sha256","source_x0","source_y0",
                               "orientation","ncc","exact_pixel_fraction","peak_margin","normalized_rmse")}
    w,h=row["chip_width"],row["chip_height"]
    require(m["status"]=="metadata_parsed" and row["measurement_sha256"]==m["measurement_sha256"] and
            row["polarization"]==m["polarization"] and row["source_x0"]+w<=m["width_px"] and row["source_y0"]+h<=m["height_px"],
            "Registration/measurement lineage or extent differs")
    return dict(**fields,width_px=w,height_px=h,**affine(row),status="provisional_pixel_transform")


def coordinate_rows(t,grid):
    w,h=t["width_px"],t["height_px"]
    points=(("chip_center",(w-1)/2,(h-1)/2),("upper_left_center",0.,0.),("upper_right_center",w-1.,0.),
            ("lower_left_center",0.,h-1.),("lower_right_center",w-1.,h-1.))
    for kind,x,y in points:
        sx,sy=source_xy(t,x,y)
        yield dict(**{k:t[k] for k in ("scene_id","raster_id","polarization","measurement_path")},
                   point_kind=kind,chip_x=x,chip_y=y,source_x=sx,source_y=sy,
                   **(grid.interpolate(sx,sy) if grid else dict(status="grid_unavailable")))


def grids_for(measures,points):
    by_path=defaultdict(list)
    for row in points:
        by_path[(row["scene_id"],row["measurement_path"])].append(row)
    grids={}
    for k,m in measures.items():
        if m["status"]!="metadata_parsed":
            continue
        try:
            require(all(p["member_path"]==m["annotation_path"] and p["member_sha256"]==m["annotation_sha256"] for p in by_path[k]),
                    "Geolocation annotation provenance differs")
            grids[k]=Grid(by_path[k],m["width_px"],m["height_px"])
        except ValueError:
            pass
    return grids


def choose(rows, expected):
    """Require complete single-/dual-band hypotheses and no ambiguous mapping."""
    by_channel=defaultdict(list)
    for r in rows:
        by_channel[r["native_channel_index"]].append(r)
    count=rows[0]["native_channel_count"]
    if count not in (1,2) or set(by_channel)!=set(range(count)):
        return [],"native_channel_review"
    selected=[]
    for i,rs in sorted(by_channel.items()):
        permitted={rs[0]["native_polarization"]} if count==1 and rs[0]["native_polarization"] else set(expected)
        if {r["polarization"] for r in rs}!=permitted or len(rs)!=len(permitted) or any(r["ncc"] is None for r in rs):
            return [],"incomplete_band_search"
        high=[r for r in rs if r["status"]=="provisional_high_concordance"]
        if len(high)!=1:
            return [],"ambiguous_or_no_high_channel"
        selected.extend(high)
    if len({r["polarization"] for r in selected})!=count:
        return [],"band_assignment_conflict"
    if len({(r["source_x0"],r["source_y0"],r["orientation"],r["chip_width"],r["chip_height"]) for r in selected})!=1:
        return [],"independent_transform_disagreement"
    return selected,"provisional_dual_band_transform" if count==2 else "provisional_single_band_transform"


@counted_operation
def run(root,plan_path,metadata_path,registration_path):
    import pyarrow.parquet as pq
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    mp,_,mr=component(root,metadata_path,"metadata",metadata.SUPPORTED_SCHEMAS,plan)
    rp,rm,rr=component(root,registration_path,"registration",(registration.SCHEMA,),plan)
    parent=rm["identity"]["parents"]
    original,_,original_ref=component(root,parent["metadata_path"],"metadata",metadata.SUPPORTED_SCHEMAS,plan)
    require(original_ref["sha256"]==parent["metadata_manifest_sha256"],"Original registration metadata parent differs")
    # v1/v2/v3 metadata can share identical measurement bytes. Verify each
    # selected row against the exact new metadata rather than rewriting parents.
    measures={(m["scene_id"],m["measurement_path"]):m for m in pq.read_table(mp/"measurements.parquet").to_pylist()}
    grids=grids_for(measures,pq.read_table(mp/"geolocation_points.parquet").to_pylist())
    expected={r["scene_id"]:r["polarizations"] for r in plan["rows"] if r["product_type"]=="GRD"}
    grouped=defaultdict(list)
    for row in pq.read_table(rp/"registrations.parquet").to_pylist():
        grouped[row["scene_id"],row["observation_id"],row["raster_id"]].append(row)
    tables={k:[] for k in SPECS}
    for (sid,oid,rid),rows in sorted(grouped.items()):
        chosen,status=choose(rows,expected[sid])
        tables["raster_evidence"].append(dict(scene_id=sid,observation_id=oid,raster_id=rid,channels=rows[0]["native_channel_count"],
            high_hypotheses=sum(r["status"]=="provisional_high_concordance" for r in rows),selected_bands=len(chosen),status=status))
        for r in chosen:
            key=(sid,r["measurement_path"])
            t=transform(r,measures[key])
            ids=dict(observation_id=oid,native_channel_index=r["native_channel_index"])
            tables["transforms"].append(dict(**ids,**t))
            tables["coordinates"].extend(dict(**ids,**point) for point in coordinate_rows(t,grids.get(key)))
    require(ref(root,mp)==mr and ref(root,rp)==rr and ref(root,original)==original_ref,"Parent component changed")
    summary=dict(native_rasters=len(grouped),pixel_transform_candidates=len(tables["transforms"]),
        rasters_with_transform_candidates=sum(r["selected_bands"]>0 for r in tables["raster_evidence"]),
        geolocation_candidates=sum(r["status"]=="grid_interpolation_candidate" for r in tables["coordinates"]),
        coordinates_review=sum(r["status"]!="grid_interpolation_candidate" for r in tables["coordinates"]),
        verified_registrations=0,labels_transferred=0)
    summary.update({"raster_"+s:n for s,n in sorted(Counter(r["status"] for r in tables["raster_evidence"]).items())})
    return snapshots.publish(root,("enhancements","sentinel1","geolocation"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,registration=rr,policy=POLICY),SPECS,tables,summary,
        csv_tables=("raster_evidence","transforms","coordinates"))
