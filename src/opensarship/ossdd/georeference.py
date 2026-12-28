"""Conservative GeoTIFF header interpretation, not a source-scene transform.

OGC GeoTIFF 1.1 (19-008r4), model-space coordinates (x/easting/lon,
y/northing/lat). Explicit PixelIsArea vs PixelIsPoint is required.
Unsupported CRS or GCP-only headers remain evidence, not inferred maps.
"""
import json
import math

import numpy as np

GEO_KEYS = {"33550", "33922", "34264", "34735", "34736", "34737"}
POLICY = dict(crs="explicit EPSG:4326 or WGS84 UTM 32601-32660/32701-32760 only",
              pixel_reference="zero-based pixel centers; area shifts by +0.5 in each axis",
              tiepoint_tolerance_pixels=1e-6, max_condition_number=1e8,
              inverse_tolerance_pixels=1e-6, geographic="longitude/latitude degrees, no metric scale",
              projected="projected grid metres, not independently calibrated ground distance")


def numeric_list(value, length=None):
    if not isinstance(value, (list, tuple)) or (length is not None and len(value) != length):
        raise ValueError("invalid_tag_shape")
    if not all(type(v) in (int, float) and math.isfinite(v) for v in value):
        raise ValueError("nonfinite_or_nonnumeric_tag")
    return list(map(float, value))


def keys(tags):
    d = tags.get("34735")
    if not isinstance(d, list) or len(d) < 4 or not all(type(x) is int and 0 <= x <= 65535 for x in d):
        raise ValueError("missing_or_invalid_geokey_directory")
    if d[:2] != [1, 1] or d[2] not in (0, 1) or len(d) != 4 + 4*d[3]:
        raise ValueError("unsupported_geokey_directory")
    out = {}
    for i in range(4, len(d), 4):
        key, loc, n, value = d[i:i+4]
        if key in out:
            raise ValueError("duplicate_geokey")
        out[key] = value if loc == 0 and n == 1 else None
    return out


def affine(tags):
    """Return raw 2D raster-index to model-space coefficients a,b,c,d,e,f."""
    if "34264" in tags:
        if "33550" in tags or "33922" in tags:
            raise ValueError("competing_transform_encodings")
        m = numeric_list(tags["34264"], 16)
        if m[12:] != [0.,0.,0.,1.] or any(m[i] != 0 for i in (2,6,8,9)):
            raise ValueError("unsupported_nonplanar_transform")
        return np.array([[m[0],m[1],m[3]],[m[4],m[5],m[7]]]), "model_transformation"
    if "33550" not in tags or "33922" not in tags:
        raise ValueError("no_complete_affine_encoding")
    sx, sy, _ = numeric_list(tags["33550"], 3)
    t = numeric_list(tags["33922"])
    if not sx or not sy or not t or len(t)%6:
        raise ValueError("invalid_scale_or_tiepoints")
    i,j,k,x,y,z = t[:6]
    if k or z:
        raise ValueError("unsupported_3d_tiepoint")
    a = np.array([[sx,0.,x-sx*i],[0.,-sy,y+sy*j]])
    if not np.isfinite(a).all():
        raise ValueError("nonfinite_transform")
    for i,j,k,x,y,z in zip(*[iter(t)]*6):
        if k or z:
            raise ValueError("unsupported_3d_tiepoint")
        pred = a[:,:2]@np.array([i,j])+a[:,2]
        err = np.abs((pred-np.array([x,y]))/np.array([sx,sy]))
        if not np.isfinite(err).all() or max(err)>POLICY["tiepoint_tolerance_pixels"]:
            raise ValueError("inconsistent_tiepoints")
    return a, "scale_tiepoint"


def inspect(raster):
    """Return one typed diagnostic row for every source raster."""
    row = dict(raster_id=raster["raster_id"],patch_id=raster["patch_id"],file_id=raster["file_id"],
               role=raster["role"],width_px=raster["width_px"],height_px=raster["height_px"],
               tag_ids=[],status="unreadable_header",reason=None,crs_epsg=None,model_units=None,
               raster_type=None,transform_encoding=None,affine_center=None,outer_corners_xy=None,
               center_x=None,center_y=None,grid_step_x=None,grid_step_y=None,
               grid_area_per_pixel=None,inverse_residual_px=None)
    raw = raster["geotiff_tags_json"]
    if raw is None:
        return row
    tags = json.loads(raw)
    if not isinstance(tags, dict):
        raise ValueError("Invalid verified TIFF tag evidence")
    row["tag_ids"] = sorted(tags, key=int)
    if not GEO_KEYS.intersection(tags):
        row["status"] = "non_georeference_tags_only" if tags else "no_geotiff_tags"
        return row
    try:
        k = keys(tags)
        typ = k.get(1025)
        row["raster_type"] = {1:"pixel_is_area",2:"pixel_is_point"}.get(typ)
        if typ not in (1,2):
            raise ValueError("missing_or_unsupported_raster_type")
        model = k.get(1024)
        epsg = k.get(3072) if model==1 else k.get(2048) if model==2 else None
        row["crs_epsg"] = epsg
        if model==1 and epsg is not None and (32601<=epsg<=32660 or 32701<=epsg<=32760):
            if (3076 in k and k[3076]!=9001) or (2048 in k and k[2048]!=4326):
                raise ValueError("conflicting_projected_crs_units")
            row["model_units"]="projected_grid_m"
        elif model==2 and epsg==4326:
            if 2054 in k and k[2054]!=9102:
                raise ValueError("conflicting_geographic_crs_units")
            row["model_units"]="degrees"
        else:
            raise ValueError("unsupported_or_missing_crs")
        a, method = affine(tags)
        row["transform_encoding"]=method
        if not np.isfinite(a).all() or (not raster["width_px"] or not raster["height_px"]):
            raise ValueError("invalid_transform_or_raster_shape")
        lin=a[:,:2]
        cond=np.linalg.cond(lin)
        if not math.isfinite(cond) or cond>POLICY["max_condition_number"]:
            raise ValueError("singular_or_ill_conditioned_transform")
        if typ==1:
            a[:,2]+=lin@np.array([.5,.5])
        w,h=raster["width_px"],raster["height_px"]
        pix=np.array([[-.5,-.5],[w-.5,-.5],[w-.5,h-.5],[-.5,h-.5],[(w-1)/2,(h-1)/2]])
        model_xy=pix@lin.T+a[:,2]
        if not np.isfinite(model_xy).all():
            raise ValueError("nonfinite_model_coordinates")
        if row["model_units"]=="degrees" and (
                np.any(np.abs(model_xy[:,0])>180) or np.any(np.abs(model_xy[:,1])>90)):
            raise ValueError("geographic_bounds_or_antimeridian_unresolved")
        residual=float(np.max(np.abs(np.linalg.solve(lin,(model_xy-a[:,2]).T).T-pix)))
        if not math.isfinite(residual) or residual>POLICY["inverse_tolerance_pixels"]:
            raise ValueError("inverse_roundtrip_failed")
        steps=np.linalg.norm(lin,axis=0)
        area=abs(float(np.linalg.det(lin)))
        if not (np.isfinite(steps).all() and all(steps>0) and math.isfinite(area) and area>0):
            raise ValueError("invalid_grid_scale")
        row.update(status="header_affine_candidate",affine_center=a.ravel().tolist(),
                   outer_corners_xy=model_xy[:4].ravel().tolist(), center_x=float(model_xy[4,0]),
                   center_y=float(model_xy[4,1]),grid_step_x=float(steps[0]),grid_step_y=float(steps[1]),
                   grid_area_per_pixel=area,inverse_residual_px=residual)
    except (ValueError, OverflowError, np.linalg.LinAlgError) as exc:
        row.update(status="unresolved_georeference",reason=str(exc))
    return row


def patch_transform(rasters, shape_agrees):
    """Do not use mask geometry to infer an untagged SAR raster's mapping."""
    sar=[r for r in rasters if r["role"] in ("vv","vh")]
    usable=[r for r in sar if r["status"]=="header_affine_candidate"]
    if not usable:
        return "no_sar_affine_candidate", None
    if len(usable)==1:
        return "single_band_header_candidate", None
    a,b=usable
    if not shape_agrees or a["crs_epsg"]!=b["crs_epsg"] or a["raster_type"]!=b["raster_type"]:
        return "dual_band_header_conflict", None
    # Compare the normalized pixel-center transforms over the entire patch.
    lin=np.array(a["affine_center"]).reshape(2,3)[:,:2]
    diff=np.array(a["outer_corners_xy"])-np.array(b["outer_corners_xy"])
    err=np.max(np.abs(np.linalg.solve(lin,diff.reshape(4,2).T)))
    if not math.isfinite(err) or err>POLICY["tiepoint_tolerance_pixels"]:
        return "dual_band_header_conflict", None
    return "dual_band_header_agreement_candidate", a["raster_id"]
