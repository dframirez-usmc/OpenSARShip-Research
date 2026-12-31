from opensarship.sentinel1 import enhanced_validation_plan as v, enhanced_context_review as er, snapshots, spatial_vtor as sv
import pytest


def row(i,patch,kind,status=v.CANDIDATE,**kw):
    return dict(dict(nomination_id=str(i),source_scene_id="s",target_scene_id="t",observation_id="o",
        native_raster_id="r",patch_id=patch,detection_id="d"+str(i),annotation_kind=kind,status=status,
        max_context_offset_difference_m=1.),**kw)


def test_units_preserve_all_witnesses_and_do_not_merge():
    rows=[row(1,"a","rbb"),row(2,"a","aabb"),row(3,"b","aabb",max_context_offset_difference_m=0.),
        row(4,"b","rbb","target_measurement_or_offset_review"),row(5,"c","aabb",observation_id="other")]
    units,links=v.plan(rows)
    assert len(units)==2 and len(links)==5
    first=next(r for r in units if r["observation_id"]=="o")
    assert first["representative_patch_id"]=="a" and first["representative_nomination_ids"]=="1;2"
    assert first["candidate_rows"]==3 and first["both_annotation_kind_pairs"]==1
    assert v.plan(list(reversed(rows)))==(units,links)
    with pytest.raises(ValueError):v.plan(rows+[rows[0]])


def test_manifest_replay(tmp_path):
    rows=[row(1,"a","rbb"),row(2,"a","aabb")]
    spec=er.LINK
    rows=[{k.split(":")[0]:r.get(k.split(":")[0]) for k in spec.split()} for r in rows]
    p,_=snapshots.publish(tmp_path,er.FAMILY,er.SCHEMA,dict(policy=er.POLICY),{"tri_source_nominations":spec},
        {"tri_source_nominations":rows},{})
    out,s=v.run(tmp_path,p)
    assert s["review_units"]==1 and s["promoted_labels"]==0
    assert len(sv.rows(out,"nomination_links"))==2 and v.run(tmp_path,p)==(out,s)
