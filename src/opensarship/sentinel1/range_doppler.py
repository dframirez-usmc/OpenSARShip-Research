"""Independent timing-to-position diagnostics; never a coordinate replacement."""
from collections import Counter, defaultdict
from pathlib import Path
import math
import json

import numpy as np
from scipy.optimize import brentq

from .. import acquisition as acq
from ..runtime import counted_operation, progress
from ..split_exports import digest, read_json, require
from . import bulk, enrichment_discovery as discovery, enrichment_geometry as geo, enrichment_review as review, geolocation, slc_geometry, snapshots, spatial_vtor as sv

FAMILY = ("enhancements", "sentinel1", "range_doppler")
SCHEMA = "opensarship-sentinel1-range-doppler-v1"
POLICY = ("Verified POEORB ECEF UTC; stationary zero-Doppler, two-way slant range, right-looking "
          "visible WGS84 solution at ellipsoid heights 0 and +/-100 m; independent of annotation "
          "latitude/longitude; SLC native center timing checked against burst-valid samples and range "
          "axis tie knots; diagnostic only, no geolocation, registration or label correction.")
# Numerical closure tolerances, not scientific accuracy/acceptance thresholds.
HEIGHT_CLOSURE_M = RANGE_CLOSURE_M = 1e-4
RATE_CLOSURE_M_S = 1e-6
AXIS_CHECK_M = 0.05
TIME_CHECK_S = 2e-6
RESULT = ("status:s latitude:f longitude:f range_closure_m:f range_rate_m_s:f height_closure_m:f "
          "plus_100m_shift_m:f minus_100m_shift_m:f height_sensitivity_status:s annotation_offset_m:f")
BASE = "scene_id:s scope:s measurement_path:s polarization:s swath:s annotation_sha256:s asset_id:s eof_sha256:s"
PAIR = ("pair_id:s scene_id:s scope:s swath:s pol_a:s pol_b:s "
        "measurement_a:s measurement_b:s matched:i solved:i equal_timing:i "
        "annotation_comparable:i max_annotation_separation_m:f max_solution_separation_m:f "
        "median_annotation_offset_a_m:f median_annotation_offset_b_m:f status:s")
SPECS = {
    "knot_solutions": "solution_id:s " + BASE + " xpath:s line:i pixel:i azimuth_time_utc:s slant_range_time_s:f above_sea_height_m:f annotation_latitude:f annotation_longitude:f " + RESULT,
    "measurement_inversion": BASE + " knots:i solved:i height_sensitivity_solved:i median_annotation_offset_m:f p95_annotation_offset_m:f max_annotation_offset_m:f max_range_closure_m:f max_abs_range_rate_m_s:f max_height_closure_m:f status:s",
    "grid_inversion_pairs": PAIR,
    "center_solutions": "solution_id:s " + BASE + " raster_id:s observation_id:s transform_id:s measurement_id:s measurement_sha256:s source_x:f source_y:f burst_index:i burst_local_line:f azimuth_time_utc:s recomputed_azimuth_time_utc:s slant_range_time_s:f range_axis_max_residual_m:f annotation_latitude:f annotation_longitude:f original_band_separation_m:f " + RESULT,
    "center_inversion_pairs": PAIR + " raster_id:s observation_id:s original_band_separation_m:f",
    "context_grid_strata": "stratum:s target_scene:s target_swath:s iw1_grid_status:s scenes:i priors:i scored:i boundary_peaks:i concordance_candidates:i status_counts_json:s",
}


def geodetic(point):
    """ECEF metres -> WGS84 latitude/longitude degrees and ellipsoid height."""
    x, y, z = map(float, point)
    p = math.hypot(x, y)
    require(math.hypot(p, z) > 1., "Degenerate ECEF point")
    phi = math.atan2(z, p * (1 - geo.WGS84_E2))
    for _ in range(12):
        sn = math.sin(phi)
        n = geo.WGS84_A / math.sqrt(1 - geo.WGS84_E2 * sn * sn)
        new = math.atan2(z + geo.WGS84_E2 * n * sn, p)
        if abs(new - phi) < 1e-14:
            phi = new
            break
        phi = new
    sn, cs = math.sin(phi), math.cos(phi)
    height = p * cs + z * sn - geo.WGS84_A * math.sqrt(1 - geo.WGS84_E2 * sn * sn)
    return math.degrees(phi), math.degrees(math.atan2(y, x)), height


def solve(position, velocity, tau, height=0.):
    """Intersect range sphere, zero-Doppler plane and constant geodetic height.

    Plane basis: inward radial projected orthogonal to velocity, then its
    cross product with forward velocity (right). Require visible right-side
    non-nadir root; reject absent/degenerate roots, never fall back to left.
    """
    s, v = np.asarray(position, dtype=float), np.asarray(velocity, dtype=float)
    require(s.shape == v.shape == (3,) and np.isfinite(s).all() and np.isfinite(v).all()
            and math.isfinite(tau) and tau > 0 and math.isfinite(height), "Invalid range-Doppler input")
    speed = float(np.linalg.norm(v))
    radius = geo.C * tau / 2
    require(speed > 0 and geo.WGS84_A < np.linalg.norm(s) < 1e7
            and 0 < radius < 2e6, "Unsupported Sentinel-1 orbital geometry")
    forward = v / speed
    inward = -s + np.dot(s, forward) * forward
    require(np.linalg.norm(inward) > 1., "Degenerate zero-Doppler plane")
    inward /= np.linalg.norm(inward)
    right = np.cross(inward, forward)
    # Working plane coordinates; scalar evaluation avoids repeated allocations.
    ax, ay, az = radius * inward
    bx, by, bz = radius * right
    sx, sy, sz = s

    def point(theta):
        c, d = math.cos(theta), math.sin(theta)
        return sx + ax*c + bx*d, sy + ay*c + by*d, sz + az*c + bz*d

    def residual(theta):
        return geodetic(point(theta))[2] - height

    lo, hi = 0., math.pi/2
    # Nadir/tangent or non-bracketed geometries are not resolved.
    if not residual(lo) < -HEIGHT_CLOSURE_M or not residual(hi) > HEIGHT_CLOSURE_M:
        return None
    theta = brentq(residual, lo, hi, xtol=1e-13)
    p = np.asarray(point(theta))
    lat, lon, h = geodetic(p)
    phi, lam = map(math.radians, (lat, lon))
    normal = np.array([math.cos(phi)*math.cos(lam), math.cos(phi)*math.sin(lam), math.sin(phi)])
    delta = s - p
    r = float(np.linalg.norm(delta))
    rc, rate, hc = float(abs(r-radius)), float(np.dot(delta,v)/r), abs(h-height)
    if (np.dot(delta, normal) <= 0 or np.dot(p-s, right) <= 0
            or rc > RANGE_CLOSURE_M or abs(rate) > RATE_CLOSURE_M_S or hc > HEIGHT_CLOSURE_M):
        return None
    # Check inverse coordinate transform independently of the parameterization.
    if np.linalg.norm(geo.ecef(lat, lon, height) - p) > HEIGHT_CLOSURE_M:
        return None
    return dict(latitude=lat, longitude=lon, range_closure_m=rc,
                range_rate_m_s=rate, height_closure_m=hc)


def empty(status):
    return dict(status=status, latitude=None, longitude=None, range_closure_m=None,
                range_rate_m_s=None, height_closure_m=None, plus_100m_shift_m=None,
                minus_100m_shift_m=None, height_sensitivity_status="not_evaluated", annotation_offset_m=None)


def coords(r):
    return r["latitude"], r["longitude"]


def annotation_distance(a, b):
    if not all(x is not None and math.isfinite(x) for x in (*a, *b)):
        return None
    if not all(-90 <= x[0] <= 90 and -180 <= x[1] <= 180 for x in (a, b)):
        return None
    return geolocation.distance_m(a, b)


def invert(orbit, time, tau, annotation, cache):
    if orbit is None:
        return empty("no_verified_precise_orbit")
    if not time or tau is None or not math.isfinite(tau) or tau <= 0:
        return empty("timing_input_review")
    try:
        t = geo.inv.utc(time)
        key = t, tau
        if key not in cache:
            state = orbit.evaluate(t)
            result = empty("precise_interpolation_support_review" if state is None else "right_looking_root_review")
            if state is not None:
                zero = solve(*state, tau)
                if zero is not None:
                    result.update(zero, status="zero_ellipsoid_solution_diagnostic")
                    for h, field in ((100., "plus_100m_shift_m"), (-100., "minus_100m_shift_m")):
                        shifted = solve(*state, tau, h)
                        if shifted is not None:
                            result[field] = geolocation.distance_m(coords(zero), coords(shifted))
                    result["height_sensitivity_status"] = ("both_hypotheses_solved" if
                        all(result[k] is not None for k in ("plus_100m_shift_m", "minus_100m_shift_m")) else "height_hypothesis_review")
            cache[key] = result
        result = dict(cache[key])
        result["annotation_offset_m"] = annotation_distance(coords(result), annotation)
        return result
    except (ValueError, TypeError, OverflowError):
        return empty("range_doppler_input_review")


def base(s, m, aid, sha):
    return dict(scene_id=s["scene_id"], scope=s["scope"], measurement_path=m["measurement_path"],
                polarization=m["polarization"], swath=m["swath"], annotation_sha256=m["annotation_sha256"],
                asset_id=aid, eof_sha256=sha)


def knot_rows(s, m, points, aid, sha, orbit, cache):
    rows = []
    for q in sorted(points, key=lambda r: (r["line"] is None, r["line"] or 0, r["pixel"] is None, r["pixel"] or 0, r["xpath"])):
        result = (invert(orbit, q["azimuth_time_utc"], q["slant_range_time_s"], (q["latitude"], q["longitude"]), cache)
                  if q["status"] in ("present", "slc_terminal_boundary_support") else empty("annotation_knot_review"))
        rows.append(dict(base(s,m,aid,sha), solution_id=digest(["rd-knot",s["scene_id"],m["measurement_path"],m["annotation_sha256"],q["xpath"]]),
            xpath=q["xpath"], line=q["line"], pixel=q["pixel"], azimuth_time_utc=q["azimuth_time_utc"],
            slant_range_time_s=q["slant_range_time_s"], above_sea_height_m=q["height_m"],
            annotation_latitude=q["latitude"], annotation_longitude=q["longitude"], **result))
    return rows


def vals(rows, field):
    return [r[field] for r in rows if r[field] is not None]


def solved(r):
    return r["status"] == "zero_ellipsoid_solution_diagnostic"


def summarize(s,m,aid,sha,rows):
    offsets = vals(rows,"annotation_offset_m")
    count = sum(map(solved,rows))
    return dict(base(s,m,aid,sha), knots=len(rows), solved=count,
        height_sensitivity_solved=sum(r["height_sensitivity_status"]=="both_hypotheses_solved" for r in rows),
        median_annotation_offset_m=geo.percentile(offsets,50), p95_annotation_offset_m=geo.percentile(offsets,95),
        max_annotation_offset_m=geo.maximum(offsets), max_range_closure_m=geo.maximum(vals(rows,"range_closure_m")),
        max_abs_range_rate_m_s=geo.maximum([abs(v) for v in vals(rows,"range_rate_m_s")]),
        max_height_closure_m=geo.maximum(vals(rows,"height_closure_m")),
        status="all_knots_solved_diagnostic" if count==len(rows) and count else "partial_or_no_solution_review")


def pair_summary(s,a,b,matched):
    offsets, distances, same = [], [], 0
    for x,y in matched:
        d = annotation_distance((x["annotation_latitude"],x["annotation_longitude"]),(y["annotation_latitude"],y["annotation_longitude"]))
        if d is not None: offsets.append(d)
        tx=x.get("recomputed_azimuth_time_utc",x["azimuth_time_utc"])
        ty=y.get("recomputed_azimuth_time_utc",y["azimuth_time_utc"])
        if (tx and ty and x["slant_range_time_s"] is not None
                and x["slant_range_time_s"] == y["slant_range_time_s"]
                and geo.inv.utc(tx) == geo.inv.utc(ty)):
            same += 1
        if solved(x) and solved(y):
            distances.append(geolocation.distance_m(coords(x),coords(y)))
    return dict(scene_id=s["scene_id"],scope=s["scope"],swath=a["swath"],pol_a=a["polarization"],pol_b=b["polarization"],
        measurement_a=a["measurement_path"],measurement_b=b["measurement_path"],matched=len(matched),solved=len(distances),
        equal_timing=same,annotation_comparable=len(offsets),max_annotation_separation_m=geo.maximum(offsets),
        max_solution_separation_m=geo.maximum(distances),median_annotation_offset_a_m=geo.percentile(vals([x for x,_ in matched],"annotation_offset_m"),50),
        median_annotation_offset_b_m=geo.percentile(vals([y for _,y in matched],"annotation_offset_m"),50),
        status="paired_solutions_diagnostic" if distances and len(distances)==len(matched) else "pair_solution_review")


def grid_pair(s,a,b,ra,rb):
    def ix(rows):
        out = {(r["line"],r["pixel"]):r for r in rows if r["line"] is not None and r["pixel"] is not None}
        require(len(out)==len(rows),"Duplicate or missing knot indices")
        return out
    x,y=ix(ra),ix(rb)
    matched=[(x[k],y[k]) for k in sorted(x.keys()&y.keys())]
    row=pair_summary(s,a,b,matched)
    if len(matched)!=len(ra) or len(matched)!=len(rb):row["status"]="partial_grid_pair_review"
    return dict(row,pair_id=digest(["rd-grid-pair",s["scene_id"],a["measurement_path"],b["measurement_path"],a["annotation_sha256"],b["annotation_sha256"]]))


def range_axis(m,points):
    """Verify SLC sample-to-slant range using all annotation timing knots."""
    start, spacing = m["slant_range_time_s"],m["range_pixel_spacing_m"]
    if start is None or spacing is None or not all(math.isfinite(x) and x>0 for x in (start,spacing)):
        return None
    errors=[]
    for q in points:
        if q["status"] not in ("present","slc_terminal_boundary_support"):
            return None
        if q["pixel"] is None or q["slant_range_time_s"] is None or not math.isfinite(q["slant_range_time_s"]):
            return None
        errors.append(abs((q["slant_range_time_s"]-start)*geo.C/2-q["pixel"]*spacing))
    return geo.maximum(errors)


def center_row(s,m,q,points,bursts,aid,sha,orbit,cache):
    row=dict(base(s,m,aid,sha),solution_id=digest(["rd-center",q["transform_id"],q["measurement_id"],q["raster_id"]]),
        **{k:q[k] for k in ("raster_id","observation_id","transform_id","measurement_id","measurement_sha256","source_x","source_y","burst_index","burst_local_line","azimuth_time_utc")},
        recomputed_azimuth_time_utc=None,slant_range_time_s=None,range_axis_max_residual_m=None,
        annotation_latitude=q["latitude"],annotation_longitude=q["longitude"],original_band_separation_m=q["band_center_separation_m"])
    result=empty("center_timing_review")
    try:
        axis=range_axis(m,points)
        row["range_axis_max_residual_m"]=axis
        if axis is None or axis>AXIS_CHECK_M:
            return dict(row,**empty("slc_range_axis_review"))
        p,status=slc_geometry.BurstGeometry(m,bursts).point(q["source_x"],q["source_y"])
        if p is None:return dict(row,**empty(status))
        k,line,t=p;rt=slc_geometry.iso(t)
        row["recomputed_azimuth_time_utc"]=rt
        if (k==q["burst_index"] and q["burst_local_line"] is not None and abs(line-q["burst_local_line"])<1e-8
                and q["azimuth_time_utc"] and abs((geo.inv.utc(rt)-geo.inv.utc(q["azimuth_time_utc"])).total_seconds())<=TIME_CHECK_S):
            tau=m["slant_range_time_s"]+2*q["source_x"]*m["range_pixel_spacing_m"]/geo.C
            row["slant_range_time_s"]=tau
            result=invert(orbit,rt,tau,(q["latitude"],q["longitude"]),cache)
    except (ValueError,TypeError,OverflowError):
        pass
    return dict(row,**result)


def load_review(root,path,inventory_manifest,refs,meas):
    p=geo.ov.owned(root,path,review.FAMILY,direct=True)
    manifest=bulk._plain_manifest(p,review.SCHEMA)
    inventory_parents = {k:v for k,v in inventory_manifest["identity"]["parents"].items() if k not in ("policy","query_specs_sha256")}
    require(manifest["identity"]["parents"]==dict(inventory_parents,policy=review.POLICY),
            "Enrichment review does not share the inventory closeout lineage")
    bands=sv.rows(p,"slc_outlier_bands")
    require(len(bands)==read_json(p/"summary.json")["outlier_band_rows"],"Center review count differs")
    byid={sv.measurement_id(m):m for ms in meas.values() for m in ms}
    targets=defaultdict(list); wanted=set()
    for q in bands:
        m=byid[q["measurement_id"]]
        require(all(q[k]==m[k] for k in ("scene_id","measurement_sha256","annotation_sha256","swath","polarization")),"Center measurement provenance differs")
        key=m["scene_id"],m["measurement_path"],m["annotation_sha256"]
        targets[m["scene_id"]].append((m,q));wanted.add(key)
    burst_rows=defaultdict(list)
    for r in refs:
        for b in sv.rows(root/r["path"],"bursts"):
            key=b["scene_id"],b["measurement_path"],b["member_sha256"]
            if key in wanted:burst_rows[key].append(b)
    # Identical metadata can occur in older canonical components; do not choose
    # between inconsistent burst rows at the same exact annotation hash/index.
    for key,rows in burst_rows.items():
        unique={}
        for b in rows:
            idx=b["burst_index"]
            require(idx not in unique or unique[idx]==b,"Conflicting burst metadata for identical annotation")
            unique[idx]=b
        burst_rows[key]=[unique[i] for i in sorted(unique)]
    context=sv.rows(p,"context_prior_strata")
    require(sum(r["priors"] for r in context)==read_json(p/"summary.json").get("context_priors",0),"Context prior stratum count differs")
    return geo.ov.ref(root,p),targets,burst_rows,context


def context_strata(context,grid_pairs):
    """Descriptive scene/swath counts only; do not treat priors as independent trials."""
    iw1=defaultdict(list)
    for r in grid_pairs:
        if r["swath"]=="IW1" and r["max_annotation_separation_m"] is not None:
            iw1[r["scene_id"]].append(r["max_annotation_separation_m"])
    groups=defaultdict(list)
    for r in context:
        if r["target_type"]!="SLC":continue
        scene=r["target_scene"];values=iw1.get(scene,[])
        label=("iw1_annotation_separation_over_50m" if any(v>50 for v in values) else
               "iw1_comparable_no_separation_over_50m" if values else "iw1_grid_comparison_unavailable")
        for scope,sid in (("scene_swath",scene),("pooled_swath",None)):
            groups[scope,sid,r["target_swath"],label].append(r)
    result=[]
    for (scope,sid,swath,label),rows in sorted(groups.items(),key=lambda x:repr(x[0])):
        counts=Counter()
        for r in rows:counts.update(json.loads(r["status_counts_json"]))
        n=sum(r["priors"] for r in rows)
        require(sum(counts.values())==n,"Context diagnostic prior counts differ")
        result.append(dict(stratum=scope,target_scene=sid,target_swath=swath,iw1_grid_status=label,
            scenes=len({r["target_scene"] for r in rows}),priors=n,scored=sum(r["scored"] for r in rows),
            boundary_peaks=sum(r["boundary_peaks"] for r in rows),concordance_candidates=counts["context_concordance_candidate"],
            status_counts_json=json.dumps(dict(sorted(counts.items())),sort_keys=True)))
    require(sum(r["priors"] for r in result if r["stratum"]=="pooled_swath")==sum(r["priors"] for r in context if r["target_type"]=="SLC"),
            "SLC context stratum conservation differs")
    return result


@counted_operation
def run(root,inventory,*,orbit_path,review_path=None):
    root=acq.filesystem_root(Path(root))
    p,manifest,roster,_,_=discovery.open_inventory(root,inventory)
    refs,_,meas,points,_=geo.metadata_inputs(root,manifest,roster)
    parent=geo.ov.ref(root,p)
    orbit_ref,orbits,hashes,links=geo.open_orbits(root,orbit_path,parent)
    require(set(links)=={s["scene_id"] for s in roster},"Orbit source roster differs")
    review_ref=None;targets={};bursts={};context=[]
    if review_path is not None:review_ref,targets,bursts,context=load_review(root,review_path,manifest,refs,meas)
    tables={k:[] for k in SPECS}
    for s in progress(roster,total=len(roster),desc="Range-Doppler inversion",quiet=True):
        sid=s["scene_id"];link=links[sid];aid=link["asset_id"];sha=hashes.get(aid)
        orbit=orbits.get(aid) if link["status"]=="nominal_bracketed" else None
        cache={};by_swath=defaultdict(list)
        for m in sorted(meas[sid],key=lambda m:m["measurement_path"]):
            rows=knot_rows(s,m,points[sid,m["measurement_path"]],aid,sha,orbit,cache)
            tables["knot_solutions"].extend(rows);tables["measurement_inversion"].append(summarize(s,m,aid,sha,rows))
            if s["product_type"]=="SLC":by_swath[m["swath"]].append((m,rows))
        for _,group in sorted(by_swath.items(),key=lambda kv:str(kv[0])):
            if len(group)!=2 or {m["polarization"] for m,_ in group} not in ({"VV","VH"},{"HH","HV"}):continue
            (a,ra),(b,rb)=sorted(group,key=lambda v:v[0]["polarization"])
            tables["grid_inversion_pairs"].append(grid_pair(s,a,b,ra,rb))
        centers=defaultdict(list)
        for m,q in targets.get(sid,[]):
            require(s["product_type"]=="SLC","Center review not SLC")
            mp=m["measurement_path"]
            row=center_row(s,m,q,points[sid,mp],bursts.get((sid,mp,m["annotation_sha256"]),[]),aid,sha,orbit,cache)
            tables["center_solutions"].append(row);centers[row["raster_id"]].append(row)
        for raster,group in sorted(centers.items()):
            require(len(group)==2 and len({r["observation_id"] for r in group})==1 and
                    len({r["original_band_separation_m"] for r in group})==1,"Center review pair differs")
            a,b=sorted(group,key=lambda r:r["polarization"])
            require({a["polarization"],b["polarization"]} in ({"VV","VH"},{"HH","HV"}),"Center polarization pair differs")
            tables["center_inversion_pairs"].append(dict(pair_summary(s,a,b,[(a,b)]),
                pair_id=digest(["rd-center-pair",raster,a["solution_id"],b["solution_id"]]),raster_id=raster,
                observation_id=a["observation_id"],original_band_separation_m=a["original_band_separation_m"]))
    require(len({r["solution_id"] for r in tables["knot_solutions"]})==len(tables["knot_solutions"]),"Duplicate knot solution IDs")
    require(len(tables["center_solutions"])==sum(map(len,targets.values())),"Center review rows not conserved")
    tables["context_grid_strata"]=context_strata(context,tables["grid_inversion_pairs"])
    summary=dict(source_products=len(roster),measurements=len(tables["measurement_inversion"]),
        knot_status=dict(Counter(r["status"] for r in tables["knot_solutions"])),knots=len(tables["knot_solutions"]),
        max_annotation_offset_m=geo.maximum(vals(tables["knot_solutions"],"annotation_offset_m")),
        max_range_closure_m=geo.maximum(vals(tables["knot_solutions"],"range_closure_m")),
        max_height_closure_m=geo.maximum(vals(tables["knot_solutions"],"height_closure_m")),
        height_sensitivity_status=dict(Counter(r["height_sensitivity_status"] for r in tables["knot_solutions"])),
        grid_pairs=len(tables["grid_inversion_pairs"]),grid_pairs_with_annotation_separation_over_50m=sum((r["max_annotation_separation_m"] or 0)>50 for r in tables["grid_inversion_pairs"]),
        grid_equal_timing_knots=sum(r["equal_timing"] for r in tables["grid_inversion_pairs"]),
        max_grid_solution_separation_m=geo.maximum(vals(tables["grid_inversion_pairs"],"max_solution_separation_m")),
        center_rows=len(tables["center_solutions"]),center_status=dict(Counter(r["status"] for r in tables["center_solutions"])),
        center_pairs=len(tables["center_inversion_pairs"]),center_equal_timing_pairs=sum(r["equal_timing"] for r in tables["center_inversion_pairs"]),
        max_center_solution_separation_m=geo.maximum(vals(tables["center_inversion_pairs"],"max_solution_separation_m")),
        context_grid_strata=len(tables["context_grid_strata"]),
        promoted_labels=0,verified_registrations=0,downloaded_bytes=0)
    path,_=snapshots.publish(root,FAMILY,SCHEMA,dict(inventory=parent,metadata=refs,precise_orbits=orbit_ref,enrichment_review=review_ref,policy=POLICY),
        SPECS,tables,summary,csv_tables=("measurement_inversion","grid_inversion_pairs","center_solutions","center_inversion_pairs","context_grid_strata"))
    require(all(sv.rows(path,k)==v for k,v in tables.items()) and read_json(path/"summary.json")==summary,"Range-Doppler deterministic readback differs")
    return path,summary
