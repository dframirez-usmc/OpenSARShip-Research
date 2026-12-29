"""Report, but never apply, coordinate convention and geographic residual evidence."""
from collections import defaultdict
import math
from statistics import median

from . import geolocation as geo

CENTER_FIELDS="reported_center_x:f reported_center_y:f source_center_x:f source_center_y:f reported_to_source_dx:f reported_to_source_dy:f prior_center_x:f prior_center_y:f prior_to_source_dx:f prior_to_source_dy:f prior_position_id:s reported_latitude:f reported_longitude:f latitude:f longitude:f reported_to_grid_m:f band_center_separation_m:f burst_index:i exact_i_fraction:f exact_q_fraction:f status:s"
OFFSET_FIELDS="scene_id:s swath:s scope:s burst_index:i supporting_observations:i conflicting_observations:i median_dx:f median_dy:f min_dx:f max_dx:f min_dy:f max_dy:f max_residual_px:f status:s"
MIN_OBSERVATIONS=3
CONSISTENCY_TOLERANCE_PX=.25


def delta(x,y):
    return float(x-y) if x is not None and y is not None else None


def center_row(b,t,i,q,point,position):
    x,y=geo.source_xy(t,(t["width_px"]-1)/2,(t["height_px"]-1)/2)
    cx,cy=i.get("reported_center_x"),i.get("reported_center_y")
    px,py=i.get("prior_center_x"),i.get("prior_center_y")
    lat,lon=point.get("latitude"),point.get("longitude")
    reported_lat=position["latitude"] if position else None
    reported_lon=position["longitude"] if position else None
    separation=geo.distance_m((reported_lat,reported_lon),(lat,lon)) if None not in (lat,lon,reported_lat,reported_lon) else None
    return dict(**b,**{k:t[k] for k in ("swath","polarization","measurement_path","measurement_sha256")},
        reported_center_x=cx,reported_center_y=cy,source_center_x=x,source_center_y=y,
        reported_to_source_dx=delta(x,cx),reported_to_source_dy=delta(y,cy),
        prior_center_x=px,prior_center_y=py,prior_to_source_dx=delta(x,px),prior_to_source_dy=delta(y,py),
        prior_position_id=position["position_id"] if position else None,reported_latitude=reported_lat,reported_longitude=reported_lon,
        latitude=lat,longitude=lon,reported_to_grid_m=separation,burst_index=point.get("burst_index"),
        exact_i_fraction=i.get("exact_pixel_fraction"),exact_q_fraction=q.get("exact_pixel_fraction"),
        status="exact_complex_center_candidate" if i.get("exact_pixel_fraction")==q.get("exact_pixel_fraction")==1 else "nonexact_complex_center_candidate")


def summarize(centers):
    """Use only independently confirmed *dual-band exact* centers.

    Duplicate native rasters of an observation never add independent support.
    Report within-burst and whole-swath variation separately; do not predict
    new centers or infer a coordinate mapping beyond the observed support.
    """
    by_raster=defaultdict(list)
    for r in centers:by_raster[r["scene_id"],r["raster_id"]].append(r)
    groups=defaultdict(lambda:defaultdict(set))
    for _,rows in sorted(by_raster.items()):
        if len(rows)!=2 or {r["polarization"] for r in rows}!={"VV","VH"}:continue
        a,b=rows
        if None not in (a["latitude"],a["longitude"],b["latitude"],b["longitude"]):
            d=geo.distance_m((a["latitude"],a["longitude"]),(b["latitude"],b["longitude"]))
            for r in rows:r["band_center_separation_m"]=d
        if not all(r["status"]=="exact_complex_center_candidate" and r["reported_to_source_dx"] is not None and r["reported_to_source_dy"] is not None for r in rows):continue
        # A single observation can be represented by multiple rasters. Conflict
        # is preserved at the observation level rather than voting by raster.
        for r in rows:
            key=(r["scene_id"],r["swath"])
            value=(r["reported_to_source_dx"],r["reported_to_source_dy"])
            groups[(*key,"swath",None)][r["observation_id"]].add(value)
            if r["burst_index"] is not None:
                groups[(*key,"burst",r["burst_index"])][r["observation_id"]].add(value)
    result=[]
    for (sid,swath,scope,burst),observations in sorted(groups.items(),key=lambda x:(x[0][0],x[0][1],x[0][2],-1 if x[0][3] is None else x[0][3])):
        unique=[next(iter(v)) for v in observations.values() if len(v)==1]
        conflicts=sum(len(v)!=1 for v in observations.values())
        row=dict(scene_id=sid,swath=swath,scope=scope,burst_index=burst,supporting_observations=len(unique),conflicting_observations=conflicts)
        if unique:
            xs,ys=zip(*unique);mx,my=median(xs),median(ys)
            residual=max(math.hypot(x-mx,y-my) for x,y in unique)
            row.update(median_dx=mx,median_dy=my,min_dx=min(xs),max_dx=max(xs),min_dy=min(ys),max_dy=max(ys),max_residual_px=residual)
        else:residual=math.inf
        row["status"]=("offset_conflict_review" if conflicts else "offset_variation_review" if unique and residual>CONSISTENCY_TOLERANCE_PX
                       else "consistent_exact_translation_candidate" if len(unique)>=MIN_OBSERVATIONS else "insufficient_independent_observations")
        result.append(row)
    return result
