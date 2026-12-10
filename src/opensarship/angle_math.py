"""Pure angular helpers shared across ETL, Enhancements and VQA."""
import math
from numbers import Real

def bow_orientation(row):
    coords=[row.get(k) for k in ("sar_head_x","sar_head_y","sar_tail_x","sar_tail_y")]
    if any(not isinstance(x,Real) or isinstance(x,bool) or not math.isfinite(x) for x in coords):return None
    hx,hy,tx,ty=map(float,coords)
    if hx==tx and hy==ty:return None
    return math.degrees(math.atan2(hx-tx,ty-hy))%360.
