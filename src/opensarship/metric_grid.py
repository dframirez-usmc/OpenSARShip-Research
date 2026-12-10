"""Display-only local metric grids: no rotation, resampling or source mutation."""
import math
import numpy as np
from . import image_geometry as geo


def grid_transform(row,g,registered,*,nominal_supported=False):
    """Use EN fit when qualified, otherwise nominal range/azimuth sampling.

    Never assign a scale to a chip with unverified crop registration. For SLC
    the nominal local plane projection assumes a flat sea surface, not the hull.
    """
    if not registered and not nominal_supported: return None,"unavailable: sampling correspondence unverified"
    if registered and g["status"] in ("candidate","slc_frame_unverified"):
        keys=("j_east_per_x","j_east_per_y","j_north_per_x","j_north_per_y")
        v=[geo.number(g.get(k)) for k in keys]
        if all(x is not None for x in v):
            j=np.array(v).reshape(2,2)
            if abs(np.linalg.det(j))>1e-12 and np.linalg.cond(j)<100:
                return j,"local EN candidate" if g["status"]=="candidate" else "SLC EN hypothesis"
    spacing=geo.sampling(row)
    if spacing is not None:
        basis="nominal flat-sea range/azimuth" if row["product_type"]=="SLC" else "nominal range/azimuth"
        return np.diag(spacing),basis if registered else basis+" (assumed axes; midpoint)"
    return None,"unavailable: missing sampling"


def grid_segments(j,w,h,x,y,step_m=100):
    """Intersect lines of constant metric coordinate with the pixel rectangle.

    Grid cells are square in the chosen metric plane, but may appear skewed
    or rectangular in native pixels. Return an adaptive integer multiple of
    the requested step to prevent excessive visual clutter.
    """
    if not math.isfinite(step_m) or step_m<=0: raise ValueError("Grid spacing must be positive")
    j=np.asarray(j,dtype=float)
    if j.shape!=(2,2) or not np.isfinite(j).all() or abs(np.linalg.det(j))<1e-12: raise ValueError("Invalid metric grid")
    corners=np.array([[-.5,-.5],[w-.5,-.5],[w-.5,h-.5],[-.5,h-.5]])-[x,y]
    metric=corners@j.T
    step=step_m*max(1,math.ceil(float(np.ptp(metric,axis=0).max())/(14*step_m)))
    lines=[]
    for axis in (0,1):
        lo,hi=metric[:,axis].min(),metric[:,axis].max()
        for k in range(math.ceil(lo/step),math.floor(hi/step)+1):
            value=k*step;points=[]
            for a,b in zip(corners,np.roll(corners,-1,axis=0)):
                va,vb=j[axis]@a,j[axis]@b
                if abs(vb-va)<1e-12: continue
                t=(value-va)/(vb-va)
                if -1e-9<=t<=1+1e-9:
                    p=a+t*(b-a)+[x,y]
                    if not any(np.linalg.norm(p-q)<1e-7 for q in points): points.append(p)
            if len(points)>=2: lines.append((points[0],points[1]))
    return lines,step


def grid_info(row,g,w,h,x,y,registered,step_m,*,nominal_supported=False):
    j,basis=grid_transform(row,g,registered,nominal_supported=nominal_supported)
    if j is None: return {"grid_basis":basis,"grid_step_m":None,"grid_j":None}
    _,step=grid_segments(j,w,h,x,y,step_m)
    return {"grid_basis":basis,"grid_step_m":step,"grid_j":j.tolist()}


def draw_grid(ax,meta,w,h):
    if meta.get("grid_j") is None: return
    lines,step=grid_segments(meta["grid_j"],w,h,meta["anchor_x_px"],meta["anchor_y_px"],meta["grid_step_m"])
    # The step is already adapted; this second calculation is idempotent.
    for a,b in lines:
        ax.plot([a[0],b[0]],[a[1],b[1]],color="#101010",alpha=.8,lw=1.8,zorder=2)
        ax.plot([a[0],b[0]],[a[1],b[1]],color="#f5f5f5",alpha=.95,lw=.9,ls="--",zorder=2.1)
