import numpy as np
import pytest
from opensarship import directional_recovery as d
from opensarship.measurement_quality import assess_manual_length,REVIEWED_WITHHOLD
from opensarship.vqa import target

def row(**kw):
    return dict(observation_id="a",product_type="GRD",range_pixel_spacing_m=10.,azimuth_pixel_spacing_m=10.,
        sar_head_x=10.,sar_head_y=0.,sar_tail_x=0.,sar_tail_y=0.,sar_manual_length_m=100.,
        ais_speed_over_ground_knots=8.,reconstruction_record={"object_status":"ship_candidate_not_independently_verified"},
        image_records=[{"crop_registration":{"crop_status":"offset_candidate"}}],**kw)

def geom(**kw):
    g=dict(j_east_per_x=10.,j_east_per_y=0.,j_north_per_x=0.,j_north_per_y=-10.,
           inner_outer_direction_error_deg=1.,corner_direction_error_deg=4.,target_error_px=8.,median_loo_error_px=1.,p90_loo_error_px=2.)
    return dict(g,**kw)

def test_independent_direction_and_position():
    a=d.adjudicate(row(),geom(),{"H":{"value":270.}},True)
    assert a["direction_frame_candidate"] and not a["position_pass"]
    assert a["native_M"]==90 and a["native_M_star"]==270 and a["M_star_flipped"]
    assert d.jacobian(row(),geom(corner_direction_error_deg=6.1)) is None
    assert d.jacobian(row(),geom(j_east_per_x=20.)) is None

def test_manual_survives_unverified_frame():
    a=d.adjudicate(row(),{},{"H":{"value":270.}},True)
    assert a["native_M"]==90 and a["native_M_star"]==90 and not a["M_star_corroborated"]
    assert a["native_H"] is None and not a["frame_verified"]

def test_heading_conflict_candidate_withholds_and_recovers_course():
    a=d.adjudicate(row(),geom(),{"H":{"value":0.},"C":{"value":90.}},True)
    assert a["heading_conflict"] and a["H_zero_conflict"] and a["native_H"] is None and a["native_C"]==90
    assert a["native_H_raw_candidate"]==0 and a["native_M"]==90 and a["M_star_basis"]=="course_manual"
    assert a["H_withheld_reason"]=="heading_course_manual_conflict"

def test_donor_missing_only_and_no_ambiguous_links():
    a=row(ais_true_heading_deg=None,ais_datetime_utc="2016-01-01T00:00:00Z",sar_datetime_utc="2016-01-01T00:00:00Z")
    b=dict(a,observation_id="b",ais_true_heading_deg=45.)
    p=dict(slc_observation_id="a",grd_observation_id="b",identity_conflict=False,identity_evidence="identity_mmsi",scene_overlap_seconds=10.,center_chord_distance_m=10.,sar_time_difference_sec=0.)
    assert d.donor_values({"a":a,"b":b},[p])["a"]["H"]=={"value":45.,"source":"same_take_observed_donor","donor":"b"}
    assert "H" not in d.donor_values({"a":a,"b":b},[dict(p,identity_conflict=True)])["a"]
    assert d.donor_values({"a":dict(a,ais_true_heading_deg=90.),"b":b},[p])["a"]["H"]["value"]==90
    assert "H" not in d.donor_values({"a":a,"b":b,"c":dict(b,observation_id="c")},[p,dict(p,grd_observation_id="c")])["a"]

def test_measurement_only_vqa_omission():
    a=dict(row(),sar_manual_length_m=112.,eligible_sar_manual_length=True)
    assert not assess_manual_length(a)["flag_manual_length_inconsistent"]
    assert target(a,"sar_manual_length_m")[3] is None
    a["sar_manual_length_m"]=200.
    assert assess_manual_length(a)["flag_manual_length_inconsistent"]
    assert target(a,"sar_manual_length_m")[3]=="manual_length_inconsistent"
    for oid in REVIEWED_WITHHOLD:
        assert target(dict(a,observation_id=oid),"sar_manual_length_m")[3]=="manual_length_inconsistent"

def test_matched_frames():
    a=row()
    j=d.jacobian(a,geom())
    assert d.frame_comparison(a,a,j,j)["ground_frame_agrees"]
    assert not d.frame_comparison(a,a,j,-j)["ground_frame_agrees"]


def test_threshold_sensitivity_and_reflection():
    a=row()
    g=geom(inner_outer_direction_error_deg=3.,corner_direction_error_deg=7.)
    assert d.jacobian(a,g) is None
    assert d.jacobian(a,g,5.,15.) is not None
    j=d.jacobian(a,geom())
    assert not d.frame_comparison(a,a,j,np.diag([-10.,-10.]))["ground_frame_agrees"]



def test_report_stage_verifies_and_publishes_fingerprinted_directory(tmp_path):
    """Regression for v0.17.10: the literal 'product' stage fails verification."""
    parent=d.acq.filesystem_path(tmp_path)/"reports"/"directional_recovery"/d.VERSION
    parent.mkdir(parents=True)
    identity={"fixture":"publication"}
    dest=parent/d.digest(identity)
    with d.report_stage(dest) as stage:
        assert stage.name==dest.name
        assert not dest.exists()
        d.write_json(stage/"summary.json",{"observations":1})
        d.write_json(stage/"manifest.json",{"schema":d.SCHEMA,"identity":identity,
            "identity_sha256":dest.name,"files":{"summary.json":d.sha256_file(stage/"summary.json")}})
        d.verify_manifest(stage,d.SCHEMA)
    assert d.verify_manifest(dest,d.SCHEMA)["identity"]==identity
    assert d.read_json(dest/"summary.json")=={"observations":1}
    assert list(parent.iterdir())==[dest]


def test_report_stage_rejects_corrupt_artifact_before_publication(tmp_path):
    parent=d.acq.filesystem_path(tmp_path)/"reports"/"directional_recovery"/d.VERSION
    parent.mkdir(parents=True)
    identity={"fixture":"invalid"}
    dest=parent/d.digest(identity)
    with pytest.raises(ValueError,match="Artifact hash mismatch"):
        with d.report_stage(dest) as stage:
            d.write_json(stage/"summary.json",{"observations":1})
            d.write_json(stage/"manifest.json",{"schema":d.SCHEMA,"identity":identity,
                "identity_sha256":dest.name,"files":{"summary.json":d.sha256_file(stage/"summary.json")}})
            d.write_json(stage/"summary.json",{"observations":2})
    assert not dest.exists()
    assert not list(parent.iterdir())

def test_folded_axis_and_zero_diagnostics():
    from opensarship.recovery_diagnostics import fold_axis
    assert np.allclose(fold_axis(np.array([0,45,90,135,180,225,270,315,360])),[0,45,90,45,0,45,90,45,0])
    a=d.adjudicate(row(),geom(),{"H":{"value":0.},"C":{"value":0.}},True)
    assert a["H_exact_zero"] and a["C_exact_zero"] and not a["H_zero_conflict"] and a["native_H"]==0

def test_reviewed_multitarget_chip_omission_policy():
    from opensarship.omitted_observations import REVIEWED_BAD_CHIPS,POLICY
    assert len(REVIEWED_BAD_CHIPS)==1 and POLICY["reviewed_bad_chips"]==sorted(REVIEWED_BAD_CHIPS)

def test_metric_panel_uses_physical_extent_and_native_direction():
    from opensarship.recovery_diagnostics import metric_panel
    from opensarship.ground_plane_review import figure
    fig,axes=figure(None)
    ax=axes[0,0]
    extent=metric_panel(ax,np.zeros((20,10),dtype=np.uint8),[3.5,14.],"Native SLC",
        {"center":[4.5,9.5],"head":[2.,3.],"tail":[7.,16.]},{"H":0.})
    assert extent==(-17.5,17.5,-140.,140.)
    assert "Endpoint length" in ax.get_title()
    assert ax.get_aspect()==1.0
    fig.clear()


def test_zero_speed_conditional_denominator():
    import pandas as pd
    from opensarship.recovery_diagnostics import zero_speed_rates
    q=pd.DataFrame(dict(product_type=["GRD"]*5,speed_knots=[5.,5.9,5.1,6.,None],
        geographic_H=[0.,90.,None,0.,0.],geographic_C=[1.,2.,3.,0.,0.]))
    z=zero_speed_rates(q)
    h=z[(z.product_type=="all")&(z.annotation=="H")].set_index("speed_bin_start_knots")
    assert h.loc[5,"available"]==2 and h.loc[5,"rate"]==.5
    assert h.loc[6,"rate"]==1 and h.loc[5,"baseline_rate"]==pytest.approx(2/3)


def test_endpoint_transfer_anisotropic_native_and_crop_translation():
    from opensarship.recovery_diagnostics import endpoint_transfer
    native={"head":[4.,2.],"tail":[0.,0.]}
    t=np.array([[.4,0,5],[0,1.4,1],[0,0,1.]])
    stored={"head":[6.6,3.8],"tail":[5.,1.]}
    e=endpoint_transfer(native,stored,t,[4.,14.],10.)
    assert e["head_residual_m"]==pytest.approx(0,abs=1e-9)
    assert e["length_delta_m"]==pytest.approx(0,abs=1e-9)
    assert e["directed_angle_error_deg"]==pytest.approx(0,abs=1e-9)



@pytest.mark.parametrize("incoming,ordinary",[
    (r"\\?\D:\Code\OpenSARShip",r"D:\Code\OpenSARShip"),
    (r"\\?\UNC\server\share\OpenSARShip",r"\\server\share\OpenSARShip"),
    (r"D:\Code\OpenSARShip",r"D:\Code\OpenSARShip"),
])
def test_omission_inventory_uses_ordinary_etl_paths(monkeypatch,tmp_path,incoming,ordinary):
    """Regression for v0.17.13: extended Windows namespace leaked into ETL."""
    from pathlib import Path
    from opensarship import preparation, omitted_observations, recovery_diagnostics as diag
    inputs=tmp_path/"input";inputs.mkdir()
    omissions=tmp_path/"omissions";omissions.mkdir()
    d.write_json(omissions/"manifest.json",{"fixture":"omissions"})
    d.write_json(inputs/"manifest.json",{"identity":{"omissions_manifest_sha256":d.sha256_file(omissions/"manifest.json")}})
    cfg=object();obs=object();images=object();calls=[]
    def prepared(root):
        assert root==Path(ordinary)
        calls.append("prepared")
        return cfg,None,None
    def load(root,config):
        assert root==Path(ordinary) and config is cfg
        calls.append("omissions")
        return omissions,obs,images
    monkeypatch.setattr(preparation,"latest_prepared",prepared)
    monkeypatch.setattr(omitted_observations,"load_omissions",load)
    assert diag.load_omission_inventory(incoming,inputs)==(obs,images)
    assert calls==["prepared","omissions"]
    # A stale/mismatched omission artifact must still fail closed.
    d.write_json(omissions/"manifest.json",{"fixture":"different"})
    with pytest.raises(ValueError,match="omission inventory differs"):
        diag.load_omission_inventory(incoming,inputs)
