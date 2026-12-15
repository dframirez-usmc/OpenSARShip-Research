"""Conditional flat-sea SLC sampling: pixel centers, x right, y down."""
import math
import numpy as np
from scipy.ndimage import affine_transform, gaussian_filter

def ground_spacing(range_m, azimuth_m, incidence_deg):
    values = np.asarray([range_m, azimuth_m, incidence_deg], dtype=float)
    if not np.isfinite(values).all() or min(values[:2]) <= 0 or not 0 < values[2] < 90:
        raise ValueError("Invalid SLC sampling")
    return values[:2] / [math.sin(math.radians(values[2])), 1.]

def square_transform(shape, spacing, gsd, center=None, max_side=4096):
    """Preserve source pixel-edge footprint; center by padding, never crop."""
    h,w = shape
    scale = np.asarray(spacing, dtype=float) / float(gsd)
    if h <= 0 or w <= 0 or not np.isfinite(scale).all() or np.any(scale <= 0):
        raise ValueError("Invalid sampling or shape")
    c = np.asarray(center if center is not None else [(w-1)/2,(h-1)/2], dtype=float)
    if c.shape != (2,) or not np.isfinite(c).all() or np.any(c < 0) or np.any(c >= [w,h]):
        raise ValueError("Invalid center")
    radius = np.maximum(c+.5, np.array([w,h])-.5-c)*scale
    side = max(1, math.ceil(2*float(radius.max())))
    if side > max_side:
        raise ValueError("Output size exceeds safety limit")
    t = np.eye(3)
    t[:2,:2] = np.diag(scale)
    t[:2,2] = (side-1)/2 - scale*c
    return t, side

def transform_points(t, points):
    p = np.asarray(points, dtype=float)
    return p @ t[:2,:2].T + t[:2,2]

def transform_angle(t, degrees):
    a = math.radians(degrees)
    x,y = t[:2,:2] @ [math.sin(a),-math.cos(a)]
    return math.degrees(math.atan2(x,-y)) % 360

def resample(image, t, side):
    """Stored scalar or complex magnitude, per band; no display normalization.
    Mask distinguishes output pixel centers inside native footprint.
    """
    image = np.asarray(image)
    if image.ndim not in (2,3) or not np.isfinite(image).all():
        raise ValueError("Invalid raster")
    a = np.abs(image) if np.iscomplexobj(image) else image
    a = a.astype(np.float64)
    inv = np.linalg.inv(t)
    swap = np.array([[0.,1.],[1.,0.]])
    matrix = swap @ inv[:2,:2] @ swap
    offset = swap @ inv[:2,2]
    yy,xx = np.indices((side,side),dtype=float)
    p = transform_points(inv,np.stack([xx,yy],axis=-1))
    h,w = a.shape[:2]
    mask = (p[...,0]>=-.5)&(p[...,0]<w-.5)&(p[...,1]>=-.5)&(p[...,1]<h-.5)
    sigma = np.maximum(0., (np.diag(matrix)-1.)/2)
    def band(x):
        x = gaussian_filter(x,sigma,mode="nearest")
        out = affine_transform(x,matrix,offset,output_shape=(side,side),order=1,mode="nearest",prefilter=False)
        out[~mask] = 0.
        return out.astype(np.float32)
    out = band(a) if a.ndim==2 else np.stack([band(a[...,k]) for k in range(a.shape[-1])],axis=-1)
    return out,mask

def eligibility(record):
    """Independent diagnostic tiers, not approval or ground truth."""
    status=record.get("status")
    return {"position": "conditional_pass" if status in ("candidate","slc_frame_unverified") else ("failed" if status=="control_residual" else "not_established"),
            "direction": "conditional_pass" if record.get("flag_angular_checks_passed") is True else "not_established",
            "frame_verified": False}
