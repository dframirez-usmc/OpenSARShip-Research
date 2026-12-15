"""Measurement-level manual SAR length consistency; no observation removal."""
import numpy as np
from . import image_geometry as geo

POLICY={"absolute_error_m":30.0,"relative_error_fraction":0.25}
# Researcher-reviewed decisions on the v0.17.9 manual_length_outliers report.
REVIEWED_WITHHOLD=frozenset((
    "S1A_IW_GRDH_1SDV_20151008T102506_20151008T102535_008060_00B4A7_A1F1_x21046_y8104",
    "S1A_IW_GRDH_1SDV_20160608T095427_20160608T095452_011618_011C31_1A44_x11999_y13978",
    "S1A_IW_SLC__1SSV_20141219T204259_20141219T204327_003793_004879_4929_x28819_y5112",
))

def assess_manual_length(row):
    manual=geo.number(row.get("sar_manual_length_m"))
    coords=[geo.number(row.get(k)) for k in ("sar_head_x","sar_head_y","sar_tail_x","sar_tail_y")]
    spacing=geo.sampling(row)
    registered=any((im.get("crop_registration") or {}).get("crop_status")=="offset_candidate"
                   for im in row.get("image_records",[]))
    projected=None
    if registered and spacing is not None and all(v is not None for v in coords):
        projected=float(np.linalg.norm((np.array(coords[:2])-coords[2:])*spacing))
    error=abs(projected-manual) if projected is not None and manual is not None and manual>0 else None
    relative=error/manual if error is not None else None
    reviewed=row.get("observation_id") in REVIEWED_WITHHOLD
    flagged=reviewed or (error is not None and error>POLICY["absolute_error_m"] and relative>POLICY["relative_error_fraction"])
    return {"manual_length_m":manual,"endpoint_ground_length_m":projected,"absolute_error_m":error,
            "relative_error_fraction":relative,"flag_manual_length_inconsistent":bool(flagged),
            "measurement_status":"reviewed_withheld" if reviewed else "threshold_withheld" if flagged else "consistent" if error is not None else "not_assessed"}
