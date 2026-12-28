"""Synthetic validation harness tests; no local dataset or network needed."""
import hashlib
import json
from pathlib import Path
import sys
import pytest

# The utility is standalone (not installed as a scientific package).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import validate_release as vr
import validation_evidence as ve
import publish_validation as pv


def lock(path, ids):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"revision": "3_static_train_test_score10", "parents": {},
            "config": {"test_observations": len(ids)}, "class_allowlist": {}}
    data["signature"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    data["test_observation_ids"] = ids
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("profile", vr.PROFILES)
def test_fixed_plan(profile, tmp_path):
    kwargs = {'ossdd_catalog': tmp_path / 'source-catalog'} if profile == 'ossdd-vtor' else {}
    if profile in ("ossdd-association","ossdd-metadata"):
        kwargs = dict(ossdd_component=tmp_path/"component",ossdd_base_model=tmp_path/"model")
    if profile=="ossdd-final":
        kwargs=dict(ossdd_candidates=tmp_path/"candidates")
    if profile=="ossdd-candidates":
        kwargs=dict(ossdd_review=tmp_path/"review")
    if profile=="ossdd-review":
        kwargs=dict(ossdd_component=tmp_path/"component",ossdd_geometry=tmp_path/"geometry",
                    ossdd_association=tmp_path/"association",ossdd_metadata=tmp_path/"metadata")
    if profile == "sentinel1-acquisition":
        kwargs = dict(sentinel1_scene_plan=tmp_path/"scene_plan.csv")
    if profile == "ossdd-geometry":
        kwargs = dict(ossdd_component=tmp_path/"component")
    plan = vr.make_plan(profile, tmp_path, **kwargs)
    assert plan and all(s["argv"][:2] == [sys.executable, "-u"] for s in plan)
    assert all(isinstance(s["argv"], list) for s in plan)
    names = [s["name"] for s in plan]
    assert ("setup" in names) == (profile in ("setup", "full"))
    assert ("benchmark-plan" in names) == (profile in ("split-data", "full"))
    if "benchmark" in names:
        assert names.index("benchmark-plan") < names.index("benchmark") < names.index("benchmark-evidence")
    assert not list(tmp_path.iterdir())


def test_benchmark_options_are_explicit_arguments(tmp_path):
    path = tmp_path / "approved with spaces.json"
    plan = vr.make_plan("benchmark", tmp_path, explicit=path, verify_reuse=True)
    assert next(s for s in plan if s["name"]=="benchmark")["argv"][-2:] == ["--import-lock", str(path)]
    assert "--allow-new-split" not in plan[0]["argv"]
    assert plan[-1]["name"] == "benchmark-repeat-evidence"


def test_fresh_split_requires_explicit_approval(tmp_path):
    active = tmp_path / "active.json"
    with pytest.raises(ValueError, match="No existing frozen lock"):
        ve.choose_membership(active, [])
    assert ve.choose_membership(active, [], allow_new=True)["membership_sha256"] is None


def test_lock_conflict_and_preservation(tmp_path):
    a = lock(tmp_path / "active.json", ["a", "b"])
    b = lock(tmp_path / "old.json", ["a", "c"])
    before = a.read_bytes()
    with pytest.raises(ValueError, match="Conflicting frozen"):
        ve.choose_membership(a, [a, b])
    with pytest.raises(ValueError, match="Active lock differs"):
        ve.choose_membership(a, [a, b], explicit=b)
    result = ve.choose_membership(a, [a, b], explicit=a)
    assert result["membership_sha256"] == ve.membership_digest(["b", "a"])
    assert a.read_bytes() == before


def test_tee_preserves_output_and_exit_status(tmp_path):
    log = tmp_path / "child.log"
    command = [sys.executable, "-u", "-c", "import sys; print('visible'); print('stderr', file=sys.stderr); sys.exit(7)"]
    assert vr.run_command(command, log, root=tmp_path) == 7
    assert b"visible" in log.read_bytes() and b"stderr" in log.read_bytes()


def test_pytest_counts(tmp_path):
    path = tmp_path / "pytest.xml"
    path.write_text('<testsuites><testsuite tests="7" failures="1" errors="1" skipped="2"/></testsuites>')
    assert vr.pytest_counts(path) == {"tests": 7, "failed": 1, "errors": 1, "skipped": 2, "passed": 3}


def sample_report():
    return {"schema": "opensarship-local-validation-v1", "run_id": "20261208T120000Z-abcdef12",
            "commit": "a" * 40, "profile": "benchmark", "state": "PASSED",
            "origin_matches": True, "commit_verified": True,
            "branch": "secret-branch", "python_executable": "PRIVATE_PATH",
            "steps": [{"name": "benchmark-evidence", "state": "PASSED", "seconds": 1.5, "exit_code": 0,
                       "argv": ["PRIVATE_PATH"], "error": "SECRET_TRACEBACK",
                       "metrics": {"test_observations": 1212, "bad_metric": 12345,
                                   "observations": "PRIVATE_PATH", "solver_gap": float("nan")},
                       "digests": {"test_membership": "b" * 64, "unknown": "c" * 64, "split_lock": "SECRET"},
                       "local": {"observation_ids": ["PRIVATE_ID"]}}]}


def test_public_payload_allowlist():
    body = pv.public_markdown(sample_report())
    assert "1212" in body and "b" * 64 in body
    assert not any(s in body for s in ("PRIVATE", "SECRET", "secret-branch", "bad_metric", "12345", "c" * 64, "nan"))


@pytest.mark.parametrize("field,value", [("commit_verified", False), ("origin_matches", False),
                                        ("commit", "bad"), ("state", "RUNNING"), ("profile", "arbitrary")])
def test_publish_rejects_unverified_identity(field, value):
    report = sample_report()
    report[field] = value
    with pytest.raises(ValueError):
        pv.public_markdown(report)


def test_publish_dry_run_never_calls_network(tmp_path, monkeypatch):
    path = tmp_path / "validation_report.json"
    path.write_text(json.dumps(sample_report()))
    monkeypatch.setattr(pv, "gh_post", lambda *a: pytest.fail("unexpected network"))
    assert pv.publish(path, dry_run=True) is False
    assert not (tmp_path / "publication_receipt.json").exists()


def test_publish_status_and_retry(tmp_path, monkeypatch):
    path = tmp_path / "validation_report.json"
    path.write_text(json.dumps(sample_report()))
    calls = []
    def post(endpoint, payload):
        calls.append((endpoint, payload))
        if endpoint.endswith("/comments"):
            return {"html_url": pv.ISSUE_URL + "#issuecomment-123"}
        if len(calls) == 2:
            raise RuntimeError("simulated status failure")
        return {}
    monkeypatch.setattr(pv, "gh_post", post)
    with pytest.raises(RuntimeError, match="simulated"):
        pv.publish(path, yes=True)
    assert pv.publish(path, yes=True)
    assert len(calls) == 3 and calls[1][0] == calls[2][0]
    assert calls[2][1]["context"] == "local/opensarship/benchmark"
    assert calls[2][1]["state"] == "success"
    assert pv.publish(path, yes=True)
    assert len(calls) == 3


def test_explicit_tokens_removed_from_scientific_child(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "not-a-real-token")
    monkeypatch.setenv("GITHUB_TOKEN", "not-a-real-token")
    env = vr.child_environment()
    assert "GH_TOKEN" not in env and "GITHUB_TOKEN" not in env
    assert env["PYTHONUNBUFFERED"] == "1"



@pytest.mark.parametrize("state,code", [("PASSED", "1;32"), ("FAILED", "1;31"),
                                       ("RUNNING", "36"), ("BLOCKED", "1;33"),
                                       ("CANCELLED", "33"), ("PENDING", "90")])
def test_status_colors(state, code):
    assert vr.status_text(state, "always") == f"\x1b[{code}m{state}\x1b[0m"
    assert vr.status_text(state, "never") == state


def test_auto_color_respects_terminal_and_no_color(monkeypatch):
    from types import SimpleNamespace
    tty = SimpleNamespace(isatty=lambda: True)
    redirected = SimpleNamespace(isatty=lambda: False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert vr.color_enabled("auto", tty)
    assert not vr.color_enabled("auto", redirected)
    monkeypatch.setenv("NO_COLOR", "")
    assert not vr.color_enabled("auto", tty)
    assert vr.color_enabled("always", tty)
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert not vr.color_enabled("auto", tty)


def test_colored_heartbeat_does_not_change_log(tmp_path, monkeypatch):
    output = []
    monkeypatch.setattr(vr, "emit", output.append)
    log = tmp_path / "heartbeat.log"
    cmd = [sys.executable, "-u", "-c", "import time; time.sleep(0.15); print('done')"]
    assert vr.run_command(cmd, log, root=tmp_path, silence_seconds=0.02, color="always") == 0
    assert b"\x1b[36mRUNNING\x1b[0m" in b"".join(output)
    assert b"[RUNNING" in log.read_bytes() and b"\x1b" not in log.read_bytes()
    assert b"done" in log.read_bytes()


def test_vqa_profile_and_versioned_benchmark(tmp_path):
    plan=vr.make_plan('vqa',tmp_path,split_version='v2')
    assert [s['name'] for s in plan]==['pip-check','pytest','compile','vqa','vqa-evidence']
    assert plan[-1]['argv'][-2:]==['--split-version','v2']
    plan=vr.make_plan('benchmark',tmp_path,split_version='v2',allow_new=True,verify_reuse=True)
    assert '--allow-new-split' in next(s for s in plan if s['name']=='benchmark')['argv']
    assert '--allow-new-split' not in next(s for s in plan if s['name']=='benchmark-repeat')['argv']
    assert [s['name'] for s in vr.make_plan('full',tmp_path)][-2:]==['vqa','vqa-evidence']


def test_geometry_profile_is_offline_and_separate(tmp_path):
    plan=vr.make_plan('geometry',tmp_path,split_version='v2')
    assert [s['name'] for s in plan]==['pip-check','pytest','compile','geometry-evidence']
    assert plan[-1]['argv'][-2:]==['--split-version','v2']


def test_angular_profile_is_train_only(tmp_path):
    plan=vr.make_plan('angular',tmp_path,split_version='v2')
    assert [s['name'] for s in plan]==['pip-check','pytest','compile','angular-evidence']
    assert plan[-1]['argv'][-2:]==['--split-version','v2']


def test_public_states_are_not_orientation_states():
    assert pv.STATES=={'PASSED','FAILED','BLOCKED','CANCELLED'}


def test_canonical_profile_aliases(tmp_path):
    for old,new in (("unit","unit-tests"),("benchmark","split-data")):
        assert vr.canonical_profile(old)==new
        assert vr.make_plan(old,tmp_path)==vr.make_plan(new,tmp_path)


def test_versioned_publication(tmp_path, monkeypatch):
    report=sample_report()
    report.update(software_version="0.14.2.post1",split_version="v4")
    path=tmp_path/"validation_report.json"
    path.write_text(json.dumps(report))
    monkeypatch.setattr(pv,"version_at_commit",lambda *a: "0.14.2.post1")
    monkeypatch.setattr(pv,"resolve_issue",lambda version: 6)
    calls=[]
    def post(endpoint,payload):
        calls.append((endpoint,payload))
        return {"html_url":f"https://github.com/{pv.REPOSITORY}/issues/6#issuecomment-123"}
    monkeypatch.setattr(pv,"gh_post",post)
    assert pv.publish(path,yes=True)
    assert calls[0][0].endswith("/issues/6/comments")
    assert calls[1][1]["context"]=="local/opensarship/benchmark/v4"
    assert "0.14.2.post1" in calls[0][1]["body"]
    assert "Experimental split: `v4`" in calls[0][1]["body"]
    assert pv.publish(path,yes=True)
    assert len(calls)==2


def test_full_unsplit_then_split(tmp_path):
    plan=vr.make_plan("full",tmp_path,allow_new=True,split_version="v5",enhancement_version="v2")
    names=[s["name"] for s in plan]
    assert names[:3]==["pip-check","pytest","compile"]
    assert names.index("enhancements")<names.index("vqa-unsplit")<names.index("benchmark")<names.index("vqa")
    assert next(s for s in plan if s["name"]=="vqa-unsplit")["argv"][-2:]==["--enhancement-version","v2"]
    assert next(s for s in plan if s["name"]=="vqa")["argv"][-2:]==["--split-version","v5"]
    assert len(names)==len(set(names))


def test_full_publication_distinguishes_both_vqa_calls(tmp_path,monkeypatch):
    report=sample_report()
    report.update(software_version="0.15.0",profile="full",split_version="v5",enhancement_version="v2",
        steps=[{"name":"vqa-unsplit-evidence","state":"PASSED","metrics":{"all_vqa_samples":10}},
               {"name":"vqa-evidence","state":"PASSED","metrics":{"train_vqa_samples":8,"test_vqa_samples":2}}])
    bodies=pv.public_payloads(report)
    assert len(bodies)==3
    assert "all_vqa_samples" in bodies[1] and "train_vqa_samples" not in bodies[1]
    assert "train_vqa_samples" in bodies[2] and "all_vqa_samples" not in bodies[2]
    assert all(report["run_id"] in body and "0.15.0" in body for body in bodies)
    path=tmp_path/"validation_report.json";path.write_text(json.dumps(report))
    monkeypatch.setattr(pv,"version_at_commit",lambda *a:"0.15.0")
    monkeypatch.setattr(pv,"resolve_issue",lambda *a:8)
    calls=[]
    def post(endpoint,payload):
        calls.append((endpoint,payload))
        return {"html_url":f"https://github.com/{pv.REPOSITORY}/issues/8#issuecomment-{len(calls)}"}
    monkeypatch.setattr(pv,"gh_post",post)
    assert pv.publish(path,yes=True)
    assert len(calls)==4
    assert calls[-1][1]["context"]=="local/opensarship/full/v5/enh-v2"
    assert pv.publish(path,yes=True) and len(calls)==4


@pytest.mark.parametrize("profile,expected",[
    ("enhancements-VQA",("enhancements","vqa-unsplit")),
    ("enhancements-split-VQA",("enhancements","benchmark","vqa")),
    ("enhancements-VQA-split-VQA",("enhancements","vqa-unsplit","benchmark","vqa")),
    ("VQA",("vqa",)),
    ("experimental-split",("benchmark",)),
    ("setup-enhancements-VQA",("setup","enhancements","vqa-unsplit")),
    ("full",("setup","enhancements","vqa-unsplit","benchmark","vqa")),
])
def test_ordered_workflow(tmp_path,profile,expected):
    plan=vr.make_plan(profile,tmp_path,split_version="v5",enhancement_version="v2")
    names=[s["name"] for s in plan]
    assert names[:3]==["pip-check","pytest","compile"]
    assert tuple(n for n in names if n in {"setup","enhancements","vqa-unsplit","benchmark","vqa"})==expected
    assert len(names)==len(set(names))
    assert pv.public_profile_valid(vr.canonical_profile(profile))
    for step in plan:
        if step["name"]=="vqa-unsplit": assert step["argv"][-2:]==["--enhancement-version","v2"]
        if step["name"]=="vqa": assert step["argv"][-2:]==["--split-version","v5"]

@pytest.mark.parametrize("profile",["enhancements-enhancements","split-enhancements","enhancements-vqa-vqa","vqa;ls","setup-unknown","split-split","VQA-split-VQA-VQA"])
def test_invalid_workflow(tmp_path,profile):
    with pytest.raises(ValueError): vr.make_plan(profile,tmp_path)
    assert not pv.public_profile_valid(profile)

def test_composite_publication_quiet_but_payload_complete(tmp_path,monkeypatch,capsys):
    report=sample_report()
    report.update(profile="enhancements-vqa-split-vqa",software_version="0.15.4",
        enhancement_version="v2",split_version="v5",
        steps=[{"name":"vqa-unsplit-evidence","state":"PASSED","metrics":{"all_vqa_samples":10}},
               {"name":"vqa-evidence","state":"PASSED","metrics":{"train_vqa_samples":8,"test_vqa_samples":2}}])
    path=tmp_path/"validation_report.json";path.write_text(json.dumps(report))
    monkeypatch.setattr(pv,"version_at_commit",lambda *a:"0.15.4")
    monkeypatch.setattr(pv,"resolve_issue",lambda *a:8)
    calls=[]
    def post(endpoint,payload):
        calls.append((endpoint,payload))
        return {"html_url":f"https://github.com/{pv.REPOSITORY}/issues/8#issuecomment-{len(calls)}"}
    monkeypatch.setattr(pv,"gh_post",post)
    assert pv.publish(path,yes=True)
    terminal=capsys.readouterr().out
    assert "| Step |" not in terminal and "all_vqa_samples" not in terminal
    assert len(calls)==4 and "all_vqa_samples" in calls[1][1]["body"]
    assert "test_vqa_samples" in calls[2][1]["body"]
    assert calls[-1][1]["context"]=="local/opensarship/enhancements-vqa-split-vqa/v5/enh-v2"
    assert not pv.publish(path,dry_run=True)
    assert "all_vqa_samples" in capsys.readouterr().out and len(calls)==4



def test_canonical_only_setup_plan(tmp_path):
    plan=vr.make_plan("setup",tmp_path,canonical_only=True)
    setup=next(s for s in plan if s["name"]=="setup")
    assert setup["argv"][-3:]==["scripts/setup_dataset.py","--offline","--canonical-only"]
    assert plan[-1]["name"]=="setup-evidence"
    assert "--canonical-only" not in next(s for s in vr.make_plan("setup",tmp_path) if s["name"]=="setup")["argv"]
    with pytest.raises(ValueError,match="requires a setup operation"):
        vr.make_plan("integrity",tmp_path,canonical_only=True)


def test_integrity_reports_current_counts_not_old_reference(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from opensarship import preparation as prep
    ref={"counts":{"files":4,"images":2,"observations":1,"xml_files":1},"approved_reference_status":"REVIEW","reference_differences":["counts"],"count_deltas":{"observations":{"reference":99,"observed":1}},**{k:{"sha256":"a"*64} for k in ve.FINGERPRINTS}}
    monkeypatch.setattr(prep,"require_finalized_dataset",lambda root,**kw:(SimpleNamespace(output_root=tmp_path),ref))
    e=ve.integrity(tmp_path)
    assert e["metrics"]["observations"]==1 and e["metrics"]["canonical_source_verified"]
    assert e["metrics"]["scientific_reference_verified"] is False
    assert e["local"]["reference_differences"]==["counts"]


def test_ground_plane_profile_no_split(tmp_path):
    plan=vr.make_plan("ground-plane",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","ground-plane-evidence"]
    assert plan[-1]["argv"][-2:]==["--enhancement-version","unsplit_v1"]


@pytest.mark.parametrize("failure", [None, "render", "population"])
def test_ground_plane_evidence_and_publication(tmp_path, monkeypatch, failure):
    """Exercise the actual evidence collector through JSON and public payload."""
    from opensarship import ground_plane_review as gp, unsplit_inputs as ui
    from opensarship.split_exports import digest
    inputs=tmp_path/"inputs";inputs.mkdir()
    source=tmp_path/"source";source.mkdir()
    ve.write_json(source/"summary.json",{"counts":{"candidate":3,"withheld":1}})
    ve.write_json(source/"manifest.json",{"synthetic_source":True})
    identity={"fixture":"ground_plane_review"}
    review=tmp_path/digest(identity);review.mkdir()
    summary={"candidate_only":True,"source_images":5 if failure=="population" else 4,
             "crop_plans":2,"crop_plan_failures":1,"same_take_identity_pairs":2,
             "near_simultaneous_pairs":1,"conditional_heading_conflicts":1,"conditional_M_star":2,
             "rendered_comparisons":2,"rendered_pairs":1,"render_failures":1 if failure=="render" else 0,
             "median_full_padding":0.75,"median_compact_padding_predicted":0.1}
    ve.write_json(review/"summary.json",summary)
    ve.write_json(review/"manifest.json",{"schema":gp.SCHEMA,"identity":identity,
                  "identity_sha256":review.name,"files":{"summary.json":hashlib.sha256((review/"summary.json").read_bytes()).hexdigest()}})
    def inputs_for(root,version):
        assert root==tmp_path and version=="unsplit_v1"
        return inputs
    def source_for(root,actual_inputs):
        assert root==tmp_path and actual_inputs==inputs
        return source
    def review_for(root,actual_inputs,actual_source):
        assert (root,actual_inputs,actual_source)==(tmp_path,inputs,source)
        return review
    monkeypatch.setattr(ui,"build_unsplit_inputs",inputs_for)
    monkeypatch.setattr(gp,"resolve_source",source_for)
    monkeypatch.setattr(gp,"build",review_for)
    if failure:
        with pytest.raises(ValueError,match="rendering incomplete" if failure=="render" else "population mismatch"):
            ve.ground_plane_evidence(tmp_path,"unsplit_v1")
        return
    evidence=ve.ground_plane_evidence(tmp_path,"unsplit_v1")
    assert evidence["metrics"]["ground_plane_candidate_images"]==3
    assert evidence["metrics"]["ground_plane_median_compact_padding_predicted"]==0.1
    assert evidence["digests"]=={
        "ground_plane_manifest":hashlib.sha256((source/"manifest.json").read_bytes()).hexdigest(),
        "ground_plane_review_manifest":hashlib.sha256((review/"manifest.json").read_bytes()).hexdigest()}
    dest=tmp_path/"evidence.json";ve.write_json(dest,evidence)
    assert ve.read_json(dest)==evidence
    report=sample_report()
    report.update(profile="ground-plane",software_version="0.17.5",enhancement_version="unsplit_v1",
                  steps=[{"name":"ground-plane-evidence","state":"PASSED","seconds":1,"exit_code":0,**evidence}])
    body=pv.public_markdown(report)
    assert "ground_plane_median_compact_padding_predicted" in body
    assert all(value in body for value in evidence["digests"].values())
    assert str(review) not in body


def test_quality_profile_opt_in(tmp_path):
    plan=vr.make_plan("ground-plane-quality",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","ground-plane-quality-evidence"]
    assert plan[-1]["argv"][-2:]==["--enhancement-version","unsplit_v1"]


def test_quality_evidence_collection_and_publication(tmp_path,monkeypatch):
    from opensarship import enhancements as en, ground_plane_quality as gq, split_exports as se
    quality=tmp_path/"quality";review=tmp_path/"review";quality.mkdir();review.mkdir()
    for d in (quality,review):ve.write_json(d/"manifest.json",{"fixture":d.name})
    s={"candidate_only":True,"native_fallback_retained":True,"counts":{"candidate":2,"withheld":1},"crop_kinds":{"square":1,"rectangle":1},"source_images":3,"debug_saved_images":1,"vqa_geometry_eligible_images":2,"observations_with_candidate":2,"observations_with_uint8_candidate":2}
    rs={"candidate_only":True,"rendered_comparisons":2,"rendered_pairs":1,"location_review_candidates":1,"location_review_without_identity_agreement":1}
    def run(root,**kw):
        assert root==tmp_path and kw=={"offline":True,"ground_plane":True,"enhancement_version":"unsplit_v1"}
        return {"ground_plane_quality":(quality,s),"ground_plane_quality_review":(review,rs)}
    monkeypatch.setattr(en,"build_enhancements",run)
    monkeypatch.setattr(gq,"verify_quality_pixels",lambda path:2)
    monkeypatch.setattr(se,"verify_manifest",lambda *args:None)
    result=ve.ground_plane_quality_evidence(tmp_path,"unsplit_v1")
    assert result["metrics"]["quality_candidate_images"]==2
    assert result["metrics"]["quality_zero_padding_verified_images"]==2
    assert result["digests"]["quality_manifest"]==hashlib.sha256((quality/"manifest.json").read_bytes()).hexdigest()
    dest=tmp_path/"evidence.json";ve.write_json(dest,result);assert ve.read_json(dest)==result
    report=sample_report();report.update(profile="ground-plane-quality",software_version="0.17.8",enhancement_version="unsplit_v1",
        steps=[{"name":"ground-plane-quality-evidence","state":"PASSED","seconds":1,"exit_code":0,**result}])
    body=pv.public_markdown(report)
    assert "quality_candidate_images" in body and result["digests"]["quality_manifest"] in body and str(quality) not in body
    s["source_images"]=4
    with pytest.raises(ValueError,match="Quality population mismatch"):ve.ground_plane_quality_evidence(tmp_path,"unsplit_v1")


def test_directional_recovery_evidence_plan_and_publication(tmp_path,monkeypatch):
    from opensarship import enhancements as en, split_exports as se
    plan=vr.make_plan("directional-recovery",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","directional-recovery-evidence"]
    d=tmp_path/"recovery";d.mkdir()
    ve.write_json(d/"manifest.json",{"fixture":True})
    s={"candidate_only":True,"observations":10,"location_rendered":1,"location_unconfirmed":2,"manual_length_withheld":3}
    monkeypatch.setattr(en,"build_enhancements",lambda root,**kw:{"directional_recovery":(d,s)})
    monkeypatch.setattr(se,"verify_manifest",lambda *args:None)
    result=ve.directional_recovery_evidence(tmp_path,"unsplit_v1")
    assert result["metrics"]["recovery_manual_length_withheld"]==3
    report=sample_report();report.update(profile="directional-recovery",software_version="0.17.10",enhancement_version="unsplit_v1",
        steps=[{"name":"directional-recovery-evidence","state":"PASSED","seconds":1,"exit_code":0,**result}])
    body=pv.public_markdown(report)
    assert "recovery_manual_length_withheld" in body and str(d) not in body


def test_vtor_profile_no_split_and_safe_publication(tmp_path):
    plan=vr.make_plan("vtor",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","vtor-evidence"]
    report=sample_report()
    report.update(profile="vtor",software_version="0.18.0",enhancement_version="unsplit_v1",
        steps=[{"name":"vtor-evidence","state":"PASSED","seconds":1,"exit_code":0,
                "metrics":{"vtor_observations":42,"vtor_raw_mmsi":"123456789"},
                "digests":{"vtor_manifest":"a"*64},"local":{"vessel_id":"private-vessel"}}])
    body=pv.public_markdown(report)
    assert "vtor_observations" in body and "vtor_manifest" in body
    assert "123456789" not in body and "private-vessel" not in body


def test_vtor_identity_profile_and_safe_publication(tmp_path):
    plan=vr.make_plan("vtor-identity",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","vtor-identity-evidence"]
    report=sample_report()
    report.update(profile="vtor-identity",software_version="0.18.1",enhancement_version="unsplit_v1",
        steps=[{"name":"vtor-identity-evidence","state":"PASSED","seconds":1,"exit_code":0,
                "metrics":{"vtor_identity_cross_group_pairs":42,"vtor_identity_raw_mmsi":"123456789"},
                "digests":{"vtor_identity_manifest":"a"*64},"local":{"vessel_id":"private-vessel"}}])
    body=pv.public_markdown(report)
    assert "vtor_identity_cross_group_pairs" in body and "vtor_identity_manifest" in body
    assert "123456789" not in body and "private-vessel" not in body


def test_vtor_graph_profile_and_safe_publication(tmp_path):
    plan=vr.make_plan("vtor-graph",tmp_path,enhancement_version="unsplit_v1")
    assert [s["name"] for s in plan]==["pip-check","pytest","compile","vtor-graph-evidence"]
    report=sample_report()
    report.update(profile="vtor-graph",software_version="0.18.2",enhancement_version="unsplit_v1",
        steps=[{"name":"vtor-graph-evidence","state":"PASSED","seconds":1,"exit_code":0,
                "metrics":{"vtor_graph_graph_nodes":42,"vtor_graph_raw_mmsi":"123456789"},
                "digests":{"vtor_graph_manifest":"a"*64},"local":{"vessel_id":"private-vessel"}}])
    body=pv.public_markdown(report)
    assert "vtor_graph_graph_nodes" in body and "vtor_graph_manifest" in body
    assert "123456789" not in body and "private-vessel" not in body


def test_ossdd_profile_is_offline_local_only(tmp_path):
    plan = vr.make_plan("ossdd", tmp_path)
    assert plan[-1]["name"] == "ossdd-ingestion"
    assert plan[-1]["argv"][-4:] == ["scripts/setup_ossdd.py", "--offline", "--output", str(tmp_path / "ossdd.json")]
    assert "ossdd" in vr.LOCAL_ONLY
    assert not pv.public_profile_valid("ossdd")


def test_ossdd_geometry_combined_plan(tmp_path):
    c=tmp_path/"component"
    b=tmp_path/"model"
    plan=vr.make_plan("ossdd-geometry",tmp_path,ossdd_component=c)
    assert [p["name"] for p in plan][-1:]==["ossdd-geometry"]
    plan=vr.make_plan("ossdd-geometry",tmp_path,ossdd_component=c,ossdd_base_model=b,ossdd_max_patches=128)
    assert [p["name"] for p in plan][-2:]==["ossdd-geometry","ossdd-association"]
    assert plan[-1]["argv"][-2:]==["--max-patches","128"]
    with pytest.raises(ValueError,match="pilot limit requires"):
        vr.make_plan("ossdd-geometry",tmp_path,ossdd_component=c,ossdd_max_patches=128)

def test_ossdd_metadata_profile_offline_only(tmp_path):
    c,b,s=tmp_path/"component",tmp_path/"model",tmp_path/"snapshot"
    plan=vr.make_plan("ossdd-metadata",tmp_path,ossdd_component=c,ossdd_base_model=b)
    assert [p["name"] for p in plan]==["pip-check","pytest","compile","ossdd-metadata"]
    assert "--lookup-cdse" not in plan[-1]["argv"]
    plan=vr.make_plan("ossdd-metadata",tmp_path,ossdd_component=c,ossdd_base_model=b,ossdd_cdse_snapshot=s)
    assert plan[-1]["argv"][-2:]==["--cdse-snapshot",str(s)]
    with pytest.raises(ValueError,match="no pilot limit"):
        vr.make_plan("ossdd-metadata",tmp_path,ossdd_component=c,ossdd_base_model=b,ossdd_max_patches=128)
    with pytest.raises(ValueError,match="CDSE snapshot requires"):
        vr.make_plan("unit-tests",tmp_path,ossdd_cdse_snapshot=s)

def test_ossdd_review_requires_exact_artifact_paths(tmp_path):
    kw=dict(ossdd_component=tmp_path/"component",ossdd_geometry=tmp_path/"geometry",
            ossdd_association=tmp_path/"association",ossdd_metadata=tmp_path/"metadata")
    plan=vr.make_plan("ossdd-review",tmp_path,**kw)
    assert [p["name"] for p in plan]==["pip-check","pytest","compile","ossdd-review"]
    assert plan[-1]["argv"][2]=="reports/review_ossdd.py"
    assert "--metadata" in plan[-1]["argv"]
    with pytest.raises(ValueError,match="only"):
        vr.make_plan("ossdd-review",tmp_path,**kw,ossdd_base_model=tmp_path/"model")
    with pytest.raises(ValueError,match="require ossdd-review"):
        vr.make_plan("unit-tests",tmp_path,ossdd_geometry=kw["ossdd_geometry"])


def test_ossdd_candidates_profile_exact_review_local_only(tmp_path):
    path=tmp_path/"review"
    plan=vr.make_plan("ossdd-candidates",tmp_path,ossdd_review=path)
    assert [p["name"] for p in plan]==["pip-check","pytest","compile","ossdd-candidates"]
    assert plan[-1]["argv"][2]=="reports/review_ossdd_candidates.py"
    assert plan[-1]["argv"][3:5]==["--review",str(path)]
    assert not pv.public_profile_valid("ossdd-candidates")
    with pytest.raises(ValueError,match="exact --ossdd-review only"):
        vr.make_plan("ossdd-candidates",tmp_path,ossdd_review=path,ossdd_component=path)
    with pytest.raises(ValueError,match="requires ossdd-candidates"):
        vr.make_plan("unit-tests",tmp_path,ossdd_review=path)


def test_ossdd_redirected_progress_has_single_completion(tmp_path,monkeypatch):
    script=tmp_path/"review_ossdd_candidates.py"
    script.write_text("from opensarship.runtime import progress\nfor _ in progress(range(5),desc='Audit masks'): pass\n",encoding="utf-8")
    out=[]
    monkeypatch.setattr(vr,"emit",out.append)
    log=tmp_path/"progress.log"
    assert vr.run_command([sys.executable,"-u",str(script)],log,root=tmp_path,progress="never",color="never")==0
    content=log.read_text()
    assert content.count("Audit masks")==1 and "5/5" in content
    assert "\x1b" not in content and "@VTOR_PROGRESS" not in content

def test_ossdd_final_profile_exact_input_local_only(tmp_path):
    path=tmp_path/"candidates"
    plan=vr.make_plan("ossdd-final",tmp_path,ossdd_candidates=path)
    assert [p["name"] for p in plan]==["pip-check","pytest","compile","ossdd-final"]
    assert plan[-1]["argv"][2]=="reports/finalize_ossdd.py"
    assert not pv.public_profile_valid("ossdd-final")
    with pytest.raises(ValueError,match="requires exact"):
        vr.make_plan("ossdd-final",tmp_path,ossdd_candidates=path,ossdd_base_model=path)
    with pytest.raises(ValueError,match="requires ossdd-final"):
        vr.make_plan("unit-tests",tmp_path,ossdd_candidates=path)


def test_sentinel1_plan_offline_only(tmp_path):
    path = tmp_path / "scene plan.csv"
    plan = vr.make_plan("sentinel1-acquisition", tmp_path, sentinel1_scene_plan=path, sentinel1_selection="pilot")
    last = plan[-1]
    assert last["name"] == "sentinel1-acquisition"
    assert "--offline" in last["argv"] and "--download" not in last["argv"]
    assert last["argv"][last["argv"].index("--scene-plan") + 1] == str(path)
    assert last["argv"][last["argv"].index("--selection") + 1] == "pilot"
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="requires exact"):
        vr.make_plan("sentinel1-acquisition", tmp_path)
    with pytest.raises(ValueError, match="Sentinel-1 options"):
        vr.make_plan("unit-tests", tmp_path, sentinel1_scene_plan=path)
