from pathlib import Path
import csv
import numpy as np
import pytest

from opensarship.sentinel1 import enhanced_localization as loc, enhanced_review_packet as packet
from test_sentinel1_enhanced_localization import fixture, model, transform


def unit(uid,scene,status=packet.WIN,margin=.2,spread=1.):
    return dict(unit_id=uid,target_scene_id=scene,status=status,minimum_control_margin=margin,
                scored_rows=8,localization_rows=8,cross_kind_max_centroid_separation_m=spread)


def test_purposive_selection_deterministic_and_includes_exceptions():
    units=[unit(str(i),"A",margin=i/100) for i in range(10)]
    units += [unit("support","B",packet.SUPPORT),unit("competition","A","local_control_competition_review"),unit("other","B")]
    rows=[dict(unit_id="5",status="local_affine_review")]
    q=packet.select(units,rows)
    assert q==packet.select(list(reversed(units)),rows)
    assert {"0","4","9","5","support","competition","other"}<={u["unit_id"] for u in q}
    assert len(packet.select(units,rows,True))==len(units)


def test_native_burst_mask_and_extent():
    class Burst:
        lines=6
        bursts=[(0,[0,0,2,2,0,0],[5]*6),(1,[0]*6,[5]*6)]
    a=np.arange(72).reshape(12,6)
    p=[[(2,2),(4,2),(4,3),(2,3)]]
    data,extent,_,_=packet.native_crop(a,p,Burst(),0)
    assert extent==(0,6,0,6)
    assert data.mask[2,0] and not data.mask[2,2]
    with pytest.raises(ValueError,match="outside_measurement"):
        packet.native_crop(a,[[(-1,2),(4,2),(4,3),(2,3)]])
    with pytest.raises(ValueError,match="crosses_burst"):
        packet.native_crop(a,[[(2,4),(4,4),(4,7),(2,7)]],Burst(),0)


def test_packet_replay_images_and_immutable_template(tmp_path,monkeypatch):
    plan,calls=fixture(tmp_path,monkeypatch)
    p,_=loc.run(tmp_path,plan,scored=True)
    no_images,_=packet.run(tmp_path,p,metadata_only=True)
    assert len(calls)==4 and (no_images/"index.html").is_file()
    out,s=packet.run(tmp_path,p)
    assert out!=no_images and s["selected_units"]==1 and s["native_images"]==2 and s["control_images"]==1
    assert len(calls)==8 and s["promoted_labels"]==0
    assert len(list(out.glob("*.png")))==6
    with (out/"review_decisions_template.csv").open() as f:
        row=next(csv.DictReader(f))
    assert row["localization_manifest_sha256"] and row["queue_sha256"] and not row["verdict"]
    q,t=packet.run(tmp_path,p)
    assert q==out and t["reused_packet"] and len(calls)==8
    png=next(out.glob("*.png"));png.write_bytes(b"tampered")
    with pytest.raises(ValueError,match="hash mismatch"):
        packet.run(tmp_path,p)


def test_packet_rejects_geometry_only(tmp_path,monkeypatch):
    plan,_=fixture(tmp_path,monkeypatch)
    p,_=loc.run(tmp_path,plan)
    with pytest.raises(ValueError,match="scored D39"):
        packet.run(tmp_path,p,metadata_only=True)
