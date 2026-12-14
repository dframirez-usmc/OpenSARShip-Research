"""Target-proportional ground-plane chips; derived from verified full-footprint products."""
import math
import numpy as np

def chip_plan(record,factor=4.0,basis="dominant",guard_px=1.0,max_side=4096):
    """Integer crop of a full-footprint raster; keep exact GSD and affine translation.
    Match parity of the full canvas to retain its center without interpolation.
    Guard bounds cover the two registered endpoints, not a segmented vessel hull.
    """
    if not math.isfinite(factor) or factor<2 or not math.isfinite(guard_px) or guard_px<0:
        raise ValueError("Invalid context factor or guard")
    if basis not in ("dominant","euclidean"): raise ValueError("Unknown crop basis")
    points=record.get("points",{})
    if not all(k in points for k in ("head","tail","center")): raise ValueError("Registered endpoints and center required")
    ends=np.asarray([points["head"],points["tail"]],float)
    center=np.asarray(points["center"],float)
    h,w=record["output_shape"][:2]
    if h!=w or not np.isfinite(ends).all() or not np.isfinite(center).all() or not np.allclose(center,[(w-1)/2,(h-1)/2]):
        raise ValueError("Invalid registered full canvas")
    delta=ends[0]-ends[1]
    length=float(np.linalg.norm(delta))
    if length<=0: raise ValueError("Degenerate vessel endpoints")
    extent=float(np.max(np.abs(delta))) if basis=="dominant" else length
    radius=max(factor*extent/2, float(np.max(np.abs(ends-center)))+guard_px)
    side=2*math.ceil(radius)+1
    if side%2!=w%2: side+=1
    if side>max_side: raise ValueError("Compact side exceeds limit")
    start=(w-side)//2
    shift=np.eye(3);shift[:2,2]=-start
    t=shift@np.asarray(record["transform"],float)
    new_points={k:(np.asarray(v,float)-start).tolist() for k,v in points.items()}
    # Estimate discrete mask coverage from the diagonal affine footprint.
    inv=np.linalg.inv(t); native_h,native_w=record["native_shape"][:2]
    xs=np.arange(side)*inv[0,0]+inv[0,2];ys=np.arange(side)*inv[1,1]+inv[1,2]
    valid=int(((xs>=-.5)&(xs<native_w-.5)).sum()*((ys>=-.5)&(ys<native_h-.5)).sum())
    # The previous canvas bounds must also be respected (normally contains full footprint).
    grid=np.arange(side)+start
    valid=int((((xs>=-.5)&(xs<native_w-.5))&(grid>=0)&(grid<w)).sum()*(((ys>=-.5)&(ys<native_h-.5))&(grid>=0)&(grid<h)).sum())
    return {"side":side,"start":start,"transform":t.tolist(),"inverse":inv.tolist(),"points":new_points,
            "padding_fraction":1-valid/(side*side),"target_length_px":length,"target_dominant_px":float(np.max(np.abs(delta))),
            "target_length_m":length*float(record["gsd_m"]),"context_basis":basis,"context_factor":factor,"guard_px":guard_px,
            "endpoint_margin_px":float((side-1)/2-np.max(np.abs(ends-center)))}

def crop_array(array,plan):
    """Exact array slice/zero padding. Works for scalar, mask or multichannel."""
    a=np.asarray(array);side=plan["side"];start=plan["start"]
    if a.ndim not in (2,3) or a.shape[0]!=a.shape[1]: raise ValueError("Square array required")
    lo=max(0,start);hi=min(a.shape[0],start+side)
    out=np.zeros((side,side)+a.shape[2:],dtype=a.dtype)
    if hi>lo: out[lo-start:hi-start,lo-start:hi-start]=a[lo:hi,lo:hi]
    return out

def angular_distance(a,b):
    if a is None or b is None: return None
    return abs((float(a)-float(b)+180)%360-180)

def axial_distance(a,b):
    d=angular_distance(a,b)
    return None if d is None else min(d,180-d)
