"""Invert the bounded SAFE annotation interpolation, not the radar equations.

A numerical solution only proposes a search location. It is not independent
geolocation accuracy, a target identity, or a source pixel match.
"""
from bisect import bisect_right
import math
import numpy as np

from . import geolocation as geo

# A submeter numerical roundtrip tolerance is NOT a sensor accuracy threshold.
ROUNDTRIP_M=.01
TOL=1e-8


def unwrap(lon,reference):
    return reference+(lon-reference+180)%360-180


def cross(a,b):
    return a[0]*b[1]-a[1]*b[0]


def coefficients(corners):
    """A bilinear quadrilateral with a consistent nonzero Jacobian."""
    a,b,c,d=np.array(corners,dtype=np.float64)
    p,q,r=b-a,c-a,d-b-c+a
    scale=max(np.linalg.norm(p),np.linalg.norm(q),np.linalg.norm(r))
    if not math.isfinite(scale) or scale<=0:return None
    dets=[cross(p+r*v,q+r*u) for u,v in ((0,0),(0,1),(1,0),(1,1))]
    if not (min(dets)>1e-12*scale**2 or max(dets)<-1e-12*scale**2):return None
    return a,p,q,r


def inverse_bilinear(coef,target):
    """Newton solve strictly inside a nonfolded bilinear cell."""
    a,p,q,r=coef
    target=np.asarray(target,dtype=np.float64)
    # Solve in degree-space; verify forward residual in metres separately.
    u=v=.5
    for _ in range(25):
        error=a+p*u+q*v+r*u*v-target
        j=np.column_stack((p+r*v,q+r*u))
        try:du,dv=np.linalg.solve(j,error)
        except np.linalg.LinAlgError:return None
        u-=du;v-=dv
        if not np.isfinite((u,v)).all() or max(abs(u),abs(v))>1e6:return None
        if max(abs(du),abs(dv))<1e-12:break
    if not (-TOL<=u<=1+TOL and -TOL<=v<=1+TOL):return None
    return min(1.,max(0.,float(u))),min(1.,max(0.,float(v)))


def column_point(grid,x,t):
    ts,points=grid.cols[x]
    k=min(bisect_right(ts,t)-1,len(ts)-2)
    a,b=points[k:k+2]
    u=(t-a[1])/(b[1]-a[1])
    return (a[2]+u*(b[2]-a[2]),a[3]+u*(unwrap(b[3],a[3])-a[3]))


class TimeInverse:
    """Split each pair of range columns at all overlapping time knots.

    This exactly follows TimeGrid's column-specific time interpolation on
    interior nonfolded cells. No extrapolation or arbitrary nearest-neighbor
    return is permitted. Cache cells once per measurement.
    """
    def __init__(self,grid):
        self.grid=grid;self.cells=[];self.skipped_cells=0
        for x0,x1 in zip(grid.xs,grid.xs[1:]):
            ts0,ts1=grid.cols[x0][0],grid.cols[x1][0]
            lo,hi=max(ts0[0],ts1[0]),min(ts0[-1],ts1[-1])
            if lo>=hi:continue
            knots=sorted({lo,hi,*[t for t in (*ts0,*ts1) if lo<t<hi]})
            for t0,t1 in zip(knots,knots[1:]):
                corners=[column_point(grid,x,t) for x,t in ((x0,t0),(x1,t0),(x0,t1),(x1,t1))]
                lon0=corners[0][1];corners=[(lat,unwrap(lon,lon0)) for lat,lon in corners]
                lats,lons=zip(*corners)
                coef=coefficients(corners)
                if max(lons)-min(lons)>=180 or coef is None:
                    self.skipped_cells+=1;continue
                self.cells.append((x0,x1,t0,t1,lon0,min(lats),max(lats),min(lons),max(lons),coef))
        self.bounds=np.array([c[4:9] for c in self.cells],dtype=float).reshape(-1,5)

    def locate(self,lat,lon):
        if not (math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180):return []
        if not len(self.cells):return []
        ref,mnlat,mxlat,mnlon,mxlon=self.bounds.T
        targetlon=unwrap(lon,ref)
        idx=np.flatnonzero((mnlat-TOL<=lat)&(lat<=mxlat+TOL)&(mnlon-TOL<=targetlon)&(targetlon<=mxlon+TOL))
        found=[]
        for i in idx:
            cell=self.cells[int(i)];x0,x1,t0,t1=cell[:4];coef=cell[-1]
            uv=inverse_bilinear(coef,(lat,targetlon[i]))
            if uv is None:continue
            u,v=uv;x=x0+u*(x1-x0);t=t0+v*(t1-t0)
            p=self.grid.interpolate(x,t)
            if p["status"]!="slc_time_grid_interpolation_candidate":continue
            residual=geo.distance_m((lat,lon),(p["latitude"],p["longitude"]))
            if residual>ROUNDTRIP_M:continue
            if not any(abs(x-r["source_x"])<1e-5 and abs(t-r["azimuth_time_s"])<1e-6 for r in found):
                found.append(dict(source_x=x,azimuth_time_s=t,roundtrip_residual_m=residual))
        return sorted(found,key=lambda r:(r["source_x"],r["azimuth_time_s"]))


def burst_priors(burst,inverse,lat,lon):
    """Keep every distinct burst containing the same solved physical time."""
    rows=[]
    for q in inverse.locate(lat,lon):
        x,t=q["source_x"],q["azimuth_time_s"]
        for k,(start,_,_) in enumerate(burst.bursts):
            local=(t-start)/burst.dt
            if not -1e-4<=local<=burst.lines-1+1e-4:continue
            local=min(burst.lines-1.,max(0.,local))
            # Avoid false cross-burst rejection due to epoch-time rounding.
            if abs(local-round(local))<1e-4:local=float(round(local))
            y=k*burst.lines+local
            _,status=burst.point(x,y)
            rows.append(dict(source_x=x,source_y=y,burst_index=k,azimuth_time_s=t,
                roundtrip_residual_m=q["roundtrip_residual_m"],status="geographic_prior_candidate" if status=="burst_sample_candidate" else status))
    return sorted(rows,key=lambda r:(r["burst_index"],r["source_y"],r["source_x"]))


class PixelInverse:
    """Bounded inverse of the native GRD bilinear pixel-center grid."""
    def __init__(self,grid):
        self.grid=grid
        self.cells=[]
        self.skipped_cells=0
        for x0,x1 in zip(grid.xs,grid.xs[1:]):
            for y0,y1 in zip(grid.ys,grid.ys[1:]):
                points=[grid.knots[y,x] for x,y in ((x0,y0),(x1,y0),(x0,y1),(x1,y1))]
                ref=points[0][1]
                corners=[(lat,unwrap(lon,ref)) for lat,lon in points]
                lats,lons=zip(*corners)
                coef=coefficients(corners)
                if coef is None or max(lons)-min(lons)>=180:
                    self.skipped_cells+=1
                    continue
                self.cells.append((x0,x1,y0,y1,ref,min(lats),max(lats),min(lons),max(lons),coef))
        self.bounds=np.array([c[4:9] for c in self.cells],dtype=float).reshape(-1,5)

    def locate(self,lat,lon):
        if not (math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180):return []
        if not len(self.cells):return []
        ref,mnlat,mxlat,mnlon,mxlon=self.bounds.T
        targetlon=unwrap(lon,ref)
        idx=np.flatnonzero((mnlat-TOL<=lat)&(lat<=mxlat+TOL)&(mnlon-TOL<=targetlon)&(targetlon<=mxlon+TOL))
        found=[]
        for i in idx:
            x0,x1,y0,y1,*_,coef=self.cells[int(i)]
            uv=inverse_bilinear(coef,(lat,targetlon[i]))
            if uv is None:continue
            u,v=uv;x=x0+u*(x1-x0);y=y0+v*(y1-y0)
            p=self.grid.interpolate(x,y)
            if p["status"]!="grid_interpolation_candidate":continue
            residual=geo.distance_m((lat,lon),(p["latitude"],p["longitude"]))
            if residual>ROUNDTRIP_M:continue
            if not any(abs(x-r["source_x"])<1e-5 and abs(y-r["source_y"])<1e-5 for r in found):
                found.append(dict(source_x=x,source_y=y,roundtrip_residual_m=residual,status="geographic_prior_candidate"))
        return sorted(found,key=lambda r:(r["source_y"],r["source_x"]))
