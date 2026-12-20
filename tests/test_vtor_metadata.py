"""Synthetic projection checks with no external corpus."""
import json

import pandas as pd
import pytest

from opensarship import vtor_metadata as vm
from opensarship.split_exports import membership_digest, write_json


def sources(metadata):
    rows, labels = [], []
    for oid in ("0", "1"):
        groups = {k: "shared" for k in vm.rec.GROUP_FIELDS}
        groups["data_take_group_id"] = "take"
        groups["vessel_candidate_group_id"] = "group"
        groups["canonical_observation_id"] = "event"
        attrs = {}
        for f, (_, _, unit) in vm.rec.STATIC_FIELDS.items():
            attrs[f] = dict(unit=unit, original=None, raw_xml="", original_valid=False, normalization_status="missing",
                            recovery_status="unavailable", completed=dict(provenance="unavailable", value=None,
                                                                        ground_truth_verified=False))
        claims = {s: dict(classification=None, informative=False, status="missing", raw_xml="") for s in vm.tax.SOURCES}
        completed = {s: dict(vm.tax.original_view(s,c), hierarchy_path=[]) for s,c in claims.items()}
        t = dict(observation_id=oid, source_taxonomies=claims, source_labels={}, source_disagreement={})
        for s in claims:
            for field in ("category","type","provenance","inferred","hierarchy_path"):
                t[s+"_taxonomy_"+field] = completed[s].get(field)
        labels.append(t)
        rows.append(dict(observation_id=oid, xml_record_id="x"+oid, scene_id="s"+oid, **groups,
                         identity=dict(flag_identity_conflict=oid=="1"), object_status="unconfirmed", native_patch_candidate=True, classification_availability="neither",
                         taxonomy=dict(original=claims, source_disagreement={}, completed=completed),
                         rough_ais_candidate=None, static_attributes=attrs, task_candidates={"ais_class_observed": False}))
    obs = pd.DataFrame([{k:v for k,v in r.items() if k in (*vm.rec.GROUP_FIELDS, "observation_id", "scene_id", "xml_record_id")}
                        for r in rows]).assign(flag_identity_conflict=[True, True], flag_canonical_component_conflict=False,
                                               flag_task_ais_length_candidate=[True, None])
    targets = pd.DataFrame(dict(observation_id=["0", "1"], flag_observation_omitted=[False, True],
                           omission_reasons=[[], ["identity_conflict", "native_patch_quality"]],
                           flag_identity_conflict=[True, True], flag_effective_identity_conflict=[False, True],
                           singleton_iteration=None, identity_history_reason=["reinstated", "a;b"],
                           label_omissions_json=["{}", json.dumps(vm.om.identity_label_omissions({"flag_identity_conflict":True}))]))
    images = pd.DataFrame(dict(image_id=["r0","r1"], observation_id=["0","1"], flag_image_omitted=[False, True],
                               omission_reasons=[[],["omitted_observation","source_research_exclusion"]]))
    quality = images[["image_id"]].assign(flag_research_excluded=[False, True], research_exclusion_reason=["","review"])
    physical = images[["image_id","observation_id"]].assign(scene_id="s",dataset="a",source_dataset="a",product_type="SLC",
                    image_representation="Patch", resolved_polarization="VV", relative_path="x", filepath="x",
                    file_sha256="a"*64, source_image_id="x", source_image_link_status="ok", content_status="ok")
    chars = physical[["image_id","observation_id"]].assign(image_width_px=10,image_height_px=10,image_area_px=100,
            image_channel_count=1,native_dtype="uint8",decode_status="ok",layout_status="ok",source_hash_status="match",
            flag_single_pixel=False,flag_tiny_image=False,flag_all_channels_constant=False,flag_all_zero=False,
            flag_gray_low_information=False,nonfinite_value_count=0,band_count_status="ok")
    edge = dict(observation_id_a="0", observation_id_b="1", constraint_type="acquisition", evidence_id="shared")
    write_json(metadata/"summary.json", dict(observation_reason_counts={"identity_conflict":1,"native_patch_quality":1},
                  image_reason_counts={"omitted_observation":1,"source_research_exclusion":1}))
    path = metadata/"observation_reconstruction"/("v"+vm.rec.VERSION)
    (path/"relations").mkdir(parents=True, exist_ok=True)
    (path/"relations/split_constraint_edges.jsonl").write_text((json.dumps(edge)+"\n")*2)
    tables = dict(df_split_constraint_edges=pd.DataFrame([edge,edge]), df_image_research_eligibility=quality,
                  df_image_characteristics=chars, df_phase9_observation_eda=obs[["observation_id"]].assign(patch_area_px=100),
                  df_mt_taxonomy=pd.DataFrame({"mt_elaborated_type":["Cargo"]}))
    data = dict(taxonomy=pd.DataFrame(labels), reconstruction=pd.DataFrame(rows), omissions=metadata, targets=targets,
                images=images, df_compiled=obs, df_compiled_images=physical)
    return data, tables, path


def test_projection_keeps_omitted_and_unevaluated(tmp_path, monkeypatch):
    data, tables, directory = sources(tmp_path)
    monkeypatch.setattr(vm,"load_tables",lambda cfg, phase, keys: {k:tables[k] for k in keys})
    cohort = dict(target_ids=membership_digest(["0"]),image_ids=membership_digest(["r0"]))
    result = dict(vm.relations(None, data, directory, cohort, tables))
    assert set(result) == set(vm.SPECS)
    assert len(result["constraint_edges"]) == 2 and len(result["group_members"]) == 12
    assert result["target_features"]["in_measurement_view"].to_pylist() == [True, False]
    assert result["identity_screening"]["flag_effective_identity_conflict"].to_pylist() == [False, True]
    assert len(result["class_claims"]) == len(result["class_completions"]) == 4
    assert len(result["static_completions"]) == 14 and len(result["completion_donors"]) == 0
    assert len(result["label_omissions"]) == len(vm.om.IDENTITY_LABEL_FIELDS)
    assert result["task_decisions"]["candidate"].to_pylist() == [True, None, False, False]
    assert len(result["decision_reasons"]) == 8
    with pytest.raises(ValueError,match="Processing membership"):
        dict(vm.relations(None, data, directory, dict(cohort, image_ids="wrong"), tables))
    tables["df_split_constraint_edges"] = tables["df_split_constraint_edges"].iloc[:1]
    with pytest.raises(ValueError,match="witnesses"):
        dict(vm.relations(None, data, directory, cohort, tables))


def test_static_support_uses_original_other_take(tmp_path):
    data, _, _ = sources(tmp_path)
    records = {r.observation_id:r for r in data["reconstruction"].itertuples(index=False)}
    records["1"] = records["1"]._replace(data_take_group_id="other")
    attrs = records["1"].static_attributes["ais_length_m"]
    attrs.update(original=88, original_valid=True)
    attrs["completed"].update(value=88,provenance="observed_source")
    value = records["0"].static_attributes["ais_length_m"]["completed"]
    donor = dict(observation_id="1", data_take_group_id="other", acquisition_time=None,
                 identity_match_basis=["identity_imo"], observed_value=88)
    value.update(value=88,donors=[donor],donor_data_take_count=1,provenance="same_vessel_observed_donors")
    links = []
    assert len(list(vm.static_rows(records, links))) == 14 and links[0][2] == "1"
    for field, change in (("observed_value",91), ("data_take_group_id","take"), ("observation_id","unknown")):
        value["donors"] = [dict(donor, **{field:change})]
        with pytest.raises(ValueError,match="other-take"):
            list(vm.static_rows(records, []))
