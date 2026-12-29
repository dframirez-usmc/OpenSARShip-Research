"""Bounded coarse-to-fine GRD proposal search; never an acceptance test.

Block averaging is only a localization heuristic. Refinement operates on
original pixels (no interpolation or changed labels), preserving raw scores.
"""
import math
import numpy as np
from scipy.signal import fftconvolve

from ..split_exports import require
from . import registration

ORIENTATIONS=registration.ORIENTATIONS+("transpose","transpose_flip_x","transpose_flip_y","transpose_flip_xy")
POLICY=dict(factors=(4,8,16,32),default_factor=16,peaks_per_orientation=2,coarse_exclusion_cells=2,
            max_coarse_pixels=6_000_000,refine_radius_blocks=1,minimum_refine_margin=.01,
            interpretation="block-mean coarse search, eight axis orientations; raw native-window refinement; no global uniqueness or calibrated geometry")


def orientations(a):
    for base,img in (("",a),("transpose",a.T)):
        for name,b in zip(registration.ORIENTATIONS,(img,img[:,::-1],img[::-1,:],img[::-1,::-1])):
            yield (name if not base else base if name=="identity" else base+"_"+name),b


def block_means(a,factor):
    """Trim incomplete border blocks and process source strips, never cast a full scene."""
    h,w=(n//factor for n in a.shape)
    require(h*w<=POLICY["max_coarse_pixels"],"Coarse grid exceeds memory policy; select a larger block factor")
    out=np.empty((h,w),dtype=np.float64)
    for y in range(0,h,32):
        end=min(h,y+32)
        strip=a[y*factor:end*factor,:w*factor]
        out[y:end]=np.mean(strip.reshape(end-y,factor,w,factor),axis=(1,3),dtype=np.float64)
    return out


def ncc_map(source,chip):
    """FFT NCC with complete finite window coverage and stable window variances."""
    h,w=chip.shape
    if min(h,w)<3 or h>source.shape[0] or w>source.shape[1] or not np.isfinite(chip).all():
        return np.empty((0,0),dtype=np.float64)
    t=np.asarray(chip,dtype=np.float64);t=t-t.mean()
    norm_t=np.linalg.norm(t)
    if not math.isfinite(norm_t) or norm_t<=0:return np.empty((0,0),dtype=np.float64)
    a=np.asarray(source,dtype=np.float64)
    finite=np.isfinite(a)
    if not finite.any():return np.empty((0,0),dtype=np.float64)
    shifted=np.where(finite,a-float(a[finite].mean()),0.)
    n=h*w
    var=np.maximum(0,registration.integral_sum(shifted*shifted,h,w)-registration.integral_sum(shifted,h,w)**2/n)
    denominator=np.sqrt(var)*norm_t
    numerator=fftconvolve(shifted,t[::-1,::-1],mode="valid")
    with np.errstate(invalid="ignore",divide="ignore"):
        scores=np.where(denominator>0,np.clip(numerator/denominator,-1,1),-np.inf)
    if not finite.all():scores[registration.integral_sum((~finite).astype(np.int32),h,w)>0]=-np.inf
    scores[~np.isfinite(scores)]=-np.inf
    return scores


def distinct_peaks(scores,count,radius):
    """Deterministic top distinct origin hypotheses, not a score threshold."""
    scores=scores.copy()
    rows=[]
    for _ in range(count):
        if not scores.size:break
        y,x=np.unravel_index(np.argmax(scores),scores.shape)
        score=float(scores[y,x])
        if not math.isfinite(score):break
        rows.append((int(x),int(y),score))
        scores[max(0,y-radius):y+radius+1,max(0,x-radius):x+radius+1]=-np.inf
    return rows


def coarse_proposals(chip,source_coarse,factor,orientation_names=ORIENTATIONS):
    """One shortlist per orientation. Keep weak proposals for diagnosis."""
    proposals=[];hypotheses=0;orient_count=0;peak=None
    require(bool(orientation_names) and set(orientation_names)<=set(ORIENTATIONS),"Invalid coarse orientation subset")
    for orientation,img in orientations(chip):
        if orientation not in orientation_names:continue
        t=block_means(img,factor)
        scores=ncc_map(source_coarse,t)
        finite=int(np.isfinite(scores).sum())
        if not finite:continue
        orient_count+=1;hypotheses+=finite
        for x,y,ncc in distinct_peaks(scores,POLICY["peaks_per_orientation"],POLICY["coarse_exclusion_cells"]):
            peak=ncc if peak is None else max(peak,ncc)
            proposals.append((orientation,x*factor,y*factor,ncc))
    info=dict(orientations_indexed=orient_count,coarse_hypotheses=hypotheses,coarse_peak_ncc=peak,coarse_proposals=len(proposals))
    return proposals,info,("coarse_index_completed" if orient_count==len(orientation_names) else "coarse_index_incomplete_review")


def refine(source,img,x,y,factor):
    """Refine one orientation around a coarse origin at original resolution."""
    h,w=img.shape;sh,sw=source.shape
    radius=factor*POLICY["refine_radius_blocks"]
    x0=max(0,x-radius);y0=max(0,y-radius)
    x1=min(sw,x+radius+w);y1=min(sh,y+radius+h)
    if x1-x0<w or y1-y0<h:return None
    scores=ncc_map(source[y0:y1,x0:x1],img)
    peaks=distinct_peaks(scores,2,2)
    if not peaks:return None
    i,j,ncc=peaks[0]
    margin=ncc-peaks[1][2] if len(peaks)>1 else None
    boundary=(i==0 and x0>0 or j==0 and y0>0 or i==scores.shape[1]-1 and x1<sw or j==scores.shape[0]-1 and y1<sh)
    return dict(source_x0=x0+i,source_y0=y0+j,refine_ncc=ncc,refine_peak_margin=margin,refine_boundary=bool(boundary))


def aligned_block_ncc(chip,window,factor):
    """Coarse radiometric agreement at the *same native origin*, diagnostic only."""
    a=block_means(chip,factor);b=block_means(window,factor)
    if min(a.shape)<3:return None
    r=ncc_map(b,a)
    return float(r[0,0]) if r.shape==(1,1) and np.isfinite(r[0,0]) else None


def affine(row):
    """Map original chip pixel centers into the oriented source window."""
    x,y,w,h=(row[k] for k in ("source_x0","source_y0","chip_width","chip_height"))
    o=row["orientation"]
    require(o in ORIENTATIONS,"Unsupported OSSDD orientation")
    if not o.startswith("transpose"):return registration_affine(row)
    fx="flip_x" in o or o.endswith("flip_xy")
    fy="flip_y" in o or o.endswith("flip_xy")
    # Transposed source window has width=h, height=w.
    return dict(affine_a=0,affine_b=-1 if fx else 1,affine_c=x+h-1 if fx else x,
                affine_d=-1 if fy else 1,affine_e=0,affine_f=y+w-1 if fy else y)


def registration_affine(row):
    from . import geolocation
    return geolocation.affine(row)
