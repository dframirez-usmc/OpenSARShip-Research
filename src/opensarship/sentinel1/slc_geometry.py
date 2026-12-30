"""Burst-indexed SLC timing/validity and annotation-only geolocation candidates.

The SAFE geolocation grid omits burst overlap. Map a raster line through its
own burst's timing, then interpolate actual annotation tie-point times, not
the concatenated raster line indices. No orbit inversion or accuracy claim.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from .. import acquisition as acq
from ..ossdd.vtor import ref
from ..runtime import counted_operation, progress
from ..split_exports import require
from . import bulk, geolocation as geo, metadata, snapshots

POLICY="burst line validity; zero-based centers; local burst start + line interval; interpolate actual SAFE tie-point azimuth times and range pixel knots, no extrapolation or calibrated accuracy"
SCHEMA="opensarship-sentinel1-slc-geometry-v1"
MEAS="scene_id:s measurement_path:s measurement_sha256:s annotation_sha256:s polarization:s swath:s"
SPECS={
    "measurement_geometry":MEAS+" width_px:i height_px:i lines_per_burst:i burst_count:i tie_point_count:i azimuth_time_interval_s:f status:s error:s",
    "burst_geometry":MEAS+" burst_index:i raster_line_start:i raster_line_end:i azimuth_start_utc:s azimuth_last_center_utc:s overlap_next_s:f valid_lines:i valid_samples:i status:s",
}
COORD_FIELDS="burst_index:i burst_local_line:f azimuth_time_utc:s latitude:f longitude:f grid_pixel_low:i grid_pixel_high:i grid_line_low_left:i grid_line_high_left:i grid_line_low_right:i grid_line_high_right:i tie_time_span_max_s:f status:s"


def stamp(s):
    require(isinstance(s,str),"Missing annotation azimuth time")
    d=datetime.fromisoformat(s.replace("Z","+00:00"))
    require(d.tzinfo is not None,"Missing UTC offset in parsed annotation time")
    return d.astimezone(timezone.utc).timestamp()


def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()


class BurstGeometry:
    def __init__(self,m,bursts):
        self.width,self.height=m["width_px"],m["height_px"]
        self.dt=m["azimuth_time_interval_s"]
        require(type(self.width) is int and type(self.height) is int and min(self.width,self.height)>0
                and self.dt is not None and math.isfinite(self.dt) and self.dt>0,"Missing SLC dimensions or line interval")
        require(bursts and len(bursts)==m["bursts"] and self.height%len(bursts)==0,"Incoherent SLC burst count/dimensions")
        self.lines=self.height//len(bursts)
        self.bursts=[]
        for i,b in enumerate(sorted(bursts,key=lambda b:b["burst_index"])):
            require(b["burst_index"]==i and b["status"]=="present" and b["member_path"]==m["annotation_path"]
                    and b["member_sha256"]==m["annotation_sha256"],"Burst provenance or order differs")
            first,last=(json.loads(b[k]) for k in ("first_valid_samples_json","last_valid_samples_json"))
            require(len(first)==len(last)==self.lines and all(type(a) is type(z) is int and ((a==z==-1) or 0<=a<=z<self.width)
                    for a,z in zip(first,last)),"Inconsistent burst-valid sample limits")
            start=stamp(b["azimuth_time_utc"])
            require(not self.bursts or start>self.bursts[-1][0],"Nonmonotonic burst time")
            self.bursts.append((start,first,last))

    def point(self,x,y):
        if not (math.isfinite(x) and math.isfinite(y) and 0<=x<=self.width-1 and 0<=y<=self.height-1):
            return None,"outside_raster_support"
        low,high=math.floor(y),math.ceil(y)
        if low//self.lines!=high//self.lines:return None,"fractional_cross_burst_review"
        k=low//self.lines;start,first,last=self.bursts[k]
        for j in (low%self.lines,high%self.lines):
            if first[j]<0 or not first[j]<=x<=last[j]:
                return None,"outside_burst_valid_samples"
        return (k,y-k*self.lines,start+(y-k*self.lines)*self.dt),"burst_sample_candidate"

    def window_valid(self,x,y,w,h):
        if not (0<=x<=self.width-w and 0<=y<=self.height-h and w>0 and h>0):return False
        if y//self.lines!=(y+h-1)//self.lines:return False
        _,first,last=self.bursts[y//self.lines];j=y%self.lines
        return all(a>=0 and a<=x and z>=x+w-1 for a,z in zip(first[j:j+h],last[j:j+h]))

    def rows(self):
        for k,(t,first,last) in enumerate(self.bursts):
            yield dict(burst_index=k,raster_line_start=k*self.lines,raster_line_end=(k+1)*self.lines-1,
                       azimuth_start_utc=iso(t),azimuth_last_center_utc=iso(t+(self.lines-1)*self.dt),
                       overlap_next_s=t+self.lines*self.dt-self.bursts[k+1][0] if k+1<len(self.bursts) else None,
                       valid_lines=sum(x>=0 for x in first),valid_samples=sum(z-a+1 for a,z in zip(first,last) if a>=0),status="burst_geometry_candidate")


class TimeGrid:
    """Rectangular range-column grid, each column with its own time coordinates."""
    def __init__(self,m,points):
        cols=defaultdict(list);seen=set()
        for p in points:
            x,y=p["pixel"],p["line"];lat,lon=p["latitude"],p["longitude"]
            require(p["member_path"]==m["annotation_path"] and p["member_sha256"]==m["annotation_sha256"],
                    "Tie-point annotation provenance differs")
            require(type(x) is type(y) is int and 0<=x<m["width_px"] and
                    ((p["status"]=="present" and 0<=y<m["height_px"]) or
                     (p["status"]=="slc_terminal_boundary_support" and y==m["height_px"])),
                    "Unsupported tie-point status or range")
            require((x,y) not in seen and lat is not None and lon is not None and -90<=lat<=90 and -180<=lon<=180,
                    "Invalid or duplicate tie point")
            seen.add((x,y));cols[x].append((y,stamp(p["azimuth_time_utc"]),lat,lon))
        self.xs=sorted(cols);require(len(self.xs)>=2,"Insufficient range knots")
        lines=None;self.cols={}
        for x in self.xs:
            c=sorted(cols[x]);ys=[p[0] for p in c];ts=[p[1] for p in c]
            require(len(ys)>=2 and (lines is None or ys==lines) and all(b>a for a,b in zip(ts,ts[1:])),
                    "Expected rectangular grid with strictly ordered tie-point times")
            lines=ys;self.cols[x]=(ts,c)

    def interpolate(self,x,t):
        if not (math.isfinite(x) and math.isfinite(t) and self.xs[0]<=x<=self.xs[-1]):
            return dict(status="outside_time_grid_support")
        i=min(bisect_right(self.xs,x)-1,len(self.xs)-2)
        x0,x1=self.xs[i:i+2];nodes=[];mix=[];support=[]
        for j in (x0,x1):
            ts,points=self.cols[j]
            if not ts[0]<=t<=ts[-1]:return dict(status="outside_time_grid_support")
            k=min(bisect_right(ts,t)-1,len(ts)-2);a,b=points[k:k+2]
            u=(t-a[1])/(b[1]-a[1]);nodes.extend((a,b));mix.extend((1-u,u))
            support.append((a[0],b[0],b[1]-a[1]))
        v=(x-x0)/(x1-x0);weights=[mix[0]*(1-v),mix[1]*(1-v),mix[2]*v,mix[3]*v]
        lon0=nodes[0][3];lons=[lon0+(q[3]-lon0+180)%360-180 for q in nodes]
        if max(lons)-min(lons)>=180:return dict(status="longitude_cell_discontinuous")
        return dict(latitude=sum(w*q[2] for w,q in zip(weights,nodes)),longitude=(sum(w*z for w,z in zip(weights,lons))+180)%360-180,
                    grid_pixel_low=x0,grid_pixel_high=x1,grid_line_low_left=support[0][0],grid_line_high_left=support[0][1],
                    grid_line_low_right=support[1][0],grid_line_high_right=support[1][1],
                    tie_time_span_max_s=max(q[2] for q in support),status="slc_time_grid_interpolation_candidate")


def locate(burst,grid,x,y):
    p,status=burst.point(x,y)
    if p is None:return dict(status=status)
    k,local,t=p
    return dict(burst_index=k,burst_local_line=local,azimuth_time_utc=iso(t),
                **(grid.interpolate(x,t) if grid else dict(status="slc_time_grid_unavailable")))


def load(root,plan,metadata_path,scene=None):
    import pyarrow.parquet as pq
    mp,_,mr=geo.component(root,metadata_path,"metadata",(metadata.SCHEMA,),plan)
    selected={r["scene_id"]:(r,c) for r,c in zip(plan["rows"],plan["records"]) if r["product_type"]=="SLC" and (scene is None or r["scene_id"]==scene)}
    require(bool(selected),"No selected canonical SLC scenes")
    b=defaultdict(list);g=defaultdict(list)
    for name,by in (("bursts",b),("geolocation_points",g)):
        for r in pq.read_table(mp/(name+".parquet")).to_pylist():
            if r["scene_id"] in selected:by[r["scene_id"],r["measurement_path"]].append(r)
    models={};relations={k:[] for k in SPECS}
    measures=[m for m in pq.read_table(mp/"measurements.parquet").to_pylist() if m["scene_id"] in selected]
    for m in progress(sorted(measures,key=lambda m:(m["scene_id"],m["measurement_path"])),desc="SLC burst geometry"):
        key=m["scene_id"],m["measurement_path"];base={k:m[k] for k in ("scene_id","measurement_path","measurement_sha256","annotation_sha256","polarization","swath")}
        row=dict(**base,width_px=m["width_px"],height_px=m["height_px"],burst_count=len(b[key]),tie_point_count=len(g[key]),azimuth_time_interval_s=m["azimuth_time_interval_s"])
        burst=grid=None
        try:
            require(m["status"]=="metadata_parsed","Measurement metadata requires review")
            burst=BurstGeometry(m,b[key]);row["lines_per_burst"]=burst.lines
            relations["burst_geometry"].extend(dict(**base,**q) for q in burst.rows())
            grid=TimeGrid(m,g[key]);row["status"]="slc_geometry_candidate"
        except (ValueError,KeyError,TypeError,OverflowError) as exc:
            row.update(status="slc_geometry_review",error=str(exc)[:240])
        models[key]=(m,burst,grid);relations["measurement_geometry"].append(row)
    return mp,mr,selected,models,relations


@counted_operation
def run(root,plan_path,metadata_path,*,scene=None):
    root=acq.filesystem_root(Path(root));plan=bulk.open_plan(root,plan_path)
    mp,mr,selected,models,relations=load(root,plan,metadata_path,scene)
    require(ref(root,mp)==mr,"Metadata parent changed")
    rows=relations["measurement_geometry"];summary=dict(selected_slc_products=len(selected),measurement_assets=len(rows),
        burst_geometry_candidates=len(relations["burst_geometry"]),time_grid_candidates=sum(r["status"]=="slc_geometry_candidate" for r in rows),
        geometry_reviews=sum(r["status"]!="slc_geometry_candidate" for r in rows),verified_registrations=0,labels_transferred=0)
    return snapshots.publish(root,("enhancements","sentinel1","slc_geometry"),SCHEMA,
        dict(plan=bulk._plan_ref(root,plan),metadata=mr,selected_scene=scene,policy=POLICY),SPECS,relations,summary,csv_tables=tuple(SPECS))
