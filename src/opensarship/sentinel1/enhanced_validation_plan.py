"""Deduplicate review opportunities, not vessels; retain every nomination ID.

AABB and RBB containment witnesses are not assumed to denote the same
detection. The priority is for human/localized validation, never promotion.
"""
from collections import Counter, defaultdict
from pathlib import Path

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..split_exports import digest, require
from . import bulk, enhanced_context_review as er, snapshots, spatial_vtor as sv

FAMILY=("enhancements","sentinel1","enhanced_validation_plan")
SCHEMA="opensarship-sentinel1-enhanced-validation-plan-v1"
POLICY="One observation/target review unit; preserve all underlying nominations; prefer co-supported annotation kinds for review only, then minimum maximum context-offset difference and stable IDs; no identity or label acceptance."
CANDIDATE="tri_source_localized_vessel_review_candidate"
UNITS=("unit_id:s observation_id:s source_scene_id:s target_scene_id:s nomination_rows:i candidate_rows:i "
       "distinct_patch_raster_pairs:i both_annotation_kind_pairs:i representative_patch_id:s "
       "representative_native_raster_id:s representative_nomination_ids:s status:s")
LINKS="unit_id:s nomination_id:s patch_id:s native_raster_id:s detection_id:s annotation_kind:s status:s"
SPECS=dict(review_units=UNITS,nomination_links=LINKS)


def plan(rows):
    sv.index(rows,lambda r:r["nomination_id"])
    groups=defaultdict(list)
    for r in rows:groups[r["observation_id"],r["source_scene_id"],r["target_scene_id"]].append(r)
    units=[];links=[]
    for (o,s,t),rs in sorted(groups.items()):
        uid=digest(["d39-validation-unit",o,s,t]);pairs=defaultdict(list)
        for r in sorted(rs,key=lambda r:r["nomination_id"]):
            links.append(dict(unit_id=uid,nomination_id=r["nomination_id"],patch_id=r["patch_id"],
                native_raster_id=r["native_raster_id"],detection_id=r["detection_id"],
                annotation_kind=r["annotation_kind"],status=r["status"]))
            if r["status"]==CANDIDATE:
                require(r["annotation_kind"] in ("aabb","rbb") and r["max_context_offset_difference_m"] is not None,
                    "Invalid localized candidate witness")
                pairs[r["patch_id"],r["native_raster_id"]].append(r)
        dual=lambda rr:{r["annotation_kind"] for r in rr}=={"aabb","rbb"}
        ranked=sorted(pairs,key=lambda k:(not dual(pairs[k]),max(r["max_context_offset_difference_m"] for r in pairs[k]),k))
        best=ranked[0] if ranked else None
        units.append(dict(unit_id=uid,observation_id=o,source_scene_id=s,target_scene_id=t,nomination_rows=len(rs),
            candidate_rows=sum(len(v) for v in pairs.values()),distinct_patch_raster_pairs=len(pairs),
            both_annotation_kind_pairs=sum(dual(v) for v in pairs.values()),
            representative_patch_id=best[0] if best else None,representative_native_raster_id=best[1] if best else None,
            representative_nomination_ids=";".join(sorted(r["nomination_id"] for r in pairs[best])) if best else None,
            status=("both_annotation_kinds_review" if dual(pairs[best]) else "single_annotation_kind_review") if best else "no_localized_candidate_review"))
    return units,links


def run(root,review_path):
    root=acq.filesystem_root(Path(root));p=ov.owned(root,review_path,er.FAMILY,direct=True)
    m=bulk._plain_manifest(p,er.SCHEMA)
    require(m["identity"]["parents"]["policy"]==er.POLICY,"Enhanced review policy differs")
    rs=sv.rows(p,"tri_source_nominations")
    require(len(rs)==m["counts"]["tri_source_nominations"] and digest(rs)==m["identity"]["relations"]["tri_source_nominations"],"Nomination relation differs")
    units,links=plan(rs)
    summary=dict(review_units=len(units),distinct_observations=len({r["observation_id"] for r in units}),
        nomination_rows=len(links),candidate_rows=sum(r["candidate_rows"] for r in units),
        patch_raster_pairs=sum(r["distinct_patch_raster_pairs"] for r in units),
        both_annotation_kind_pairs=sum(r["both_annotation_kind_pairs"] for r in units),
        status=dict(Counter(r["status"] for r in units)),verified_vessel_associations=0,promoted_labels=0,downloaded_bytes=0)
    tables=dict(review_units=units,nomination_links=links)
    out,_=snapshots.publish(root,FAMILY,SCHEMA,dict(enhanced_review=ov.ref(root,p),policy=POLICY),
        SPECS,tables,summary,csv_tables=tuple(SPECS))
    require(all(sv.rows(out,k)==v for k,v in tables.items()),"Enhanced validation plan readback differs")
    return out,summary
