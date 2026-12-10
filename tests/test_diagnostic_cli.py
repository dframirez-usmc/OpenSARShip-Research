import argparse
import pytest
from opensarship import diagnostic_cli, image_geometry, split_exports, angular_analysis, geometry_review


@pytest.mark.parametrize("mode",["geometry","angular","review"])
def test_diagnostics_dispatch(tmp_path,monkeypatch,mode):
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v1")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic",mode,"--split-version","v3"])
    seen=[]
    monkeypatch.setattr(split_exports,"latest_partition",lambda root,version: seen.append(("input",version)) or root/"inputs")
    monkeypatch.setattr(image_geometry,"build_geometry",lambda root,inputs: seen.append(("geometry",inputs)) or root/"geom")
    monkeypatch.setattr(angular_analysis,"build_angular_analysis",lambda root,inputs,geo,**kw: seen.append(("angular",kw)) or root/"angles")
    monkeypatch.setattr(geometry_review,"create_review",lambda root,inputs,geo,**kw: seen.append(("review",kw)) or root/"review")
    diagnostic_cli.run_diagnostic(tmp_path,args,parser)
    assert seen[:2]==[("input","v3"),("geometry",tmp_path/"inputs")]
    if mode!="geometry": assert seen[-1][0]==mode and seen[-1][1]["split"]=="train"


def test_angular_rejects_both_before_io(tmp_path):
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v1")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","angular","--split","both"])
    with pytest.raises(SystemExit): diagnostic_cli.run_diagnostic(tmp_path,args,parser)


@pytest.mark.parametrize("partition,parts",[(None,("train",)),("test",("test",)),("both",("train","test"))])
def test_all_reports_share_one_input_and_geometry(tmp_path,monkeypatch,partition,parts):
    from opensarship import population_review, eligibility_review
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v1")
    diagnostic_cli.add_diagnostic_arguments(parser)
    argv=["--diagnostic","all","--split-version","v5","--per-stratum","2","--per-page","4","--seed","43","--grid-m","50","--slc-ground-preview"]
    if partition: argv+=["--split",partition]
    args=parser.parse_args(argv)
    seen=[]
    monkeypatch.setattr(split_exports,"latest_partition",lambda root,version: seen.append(("input",version)) or root/"inputs")
    monkeypatch.setattr(population_review,"build_population_review",lambda root: seen.append(("population",root)) or root/"population")
    monkeypatch.setattr(eligibility_review,"build_eligibility_review",lambda root,inputs: seen.append(("eligibility",inputs)) or root/"eligibility")
    monkeypatch.setattr(image_geometry,"build_geometry",lambda root,inputs: seen.append(("geometry",inputs)) or root/"geom")
    def angular(root,inputs,geometry,**kw):
        assert inputs==tmp_path/"inputs" and geometry==tmp_path/"geom"
        seen.append(("angular",kw["split"]))
        return root/("angular-"+kw["split"])
    def review(root,inputs,geometry,**kw):
        assert inputs==tmp_path/"inputs" and geometry==tmp_path/"geom"
        assert kw["per_stratum"]==2 and kw["per_page"]==4 and kw["seed"]==43
        assert kw["grid_m"]==50 and kw["slc_ground_preview"]
        seen.append(("review",kw["split"]))
        return root/("review-"+kw["split"])
    monkeypatch.setattr(angular_analysis,"build_angular_analysis",angular)
    monkeypatch.setattr(geometry_review,"create_review",review)
    result=diagnostic_cli.run_diagnostic(tmp_path,args,parser)
    assert seen[:4]==[("input","v5"),("population",tmp_path),("eligibility",tmp_path/"inputs"),("geometry",tmp_path/"inputs")]
    assert seen[4:]==[(mode,split) for split in parts for mode in ("angular","review")]
    assert list(result)==["population","eligibility","geometry"]+[f"{mode}-{split}" for split in parts for mode in ("angular","review")]
    assert all(path.is_absolute() for path in result.values())


@pytest.mark.parametrize("flags",[["--geometry-dir","unused"],["--per-stratum","0"],["--per-page","7"],["--grid-m","nan"],["--seed","-1"]])
def test_all_reports_reject_invalid_options_before_io(tmp_path,monkeypatch,flags):
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version",default="v1")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","all",*flags])
    monkeypatch.setattr(split_exports,"latest_partition",lambda *a: pytest.fail("unexpected input lookup"))
    with pytest.raises(SystemExit): diagnostic_cli.run_diagnostic(tmp_path,args,parser)


def test_all_reports_unsplit_and_vqa(tmp_path,monkeypatch):
    from opensarship import population_review, eligibility_review, unsplit_inputs, unsplit_geometry_report, vqa_review
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","all","--enhancement-version","v1","--include-vqa"])
    seen=[]
    monkeypatch.setattr(unsplit_inputs,"build_unsplit_inputs",lambda root,version: seen.append(("input",version)) or root/"unsplit")
    monkeypatch.setattr(split_exports,"latest_partition",lambda *a: pytest.fail("Unexpected split lookup"))
    monkeypatch.setattr(population_review,"build_population_review",lambda root: seen.append(("population",root)) or root/"population")
    monkeypatch.setattr(eligibility_review,"build_eligibility_review",lambda root,inputs: seen.append(("eligibility",inputs)) or root/"eligibility")
    monkeypatch.setattr(unsplit_geometry_report,"build_unsplit_geometry",lambda root,inputs: seen.append(("geometry",inputs)) or root/"geom")
    monkeypatch.setattr(angular_analysis,"build_angular_analysis",lambda root,inputs,geometry,**kw: seen.append(("angular",kw["split"])) or root/"angular")
    monkeypatch.setattr(geometry_review,"create_review",lambda root,inputs,geometry,**kw: seen.append(("review",kw["split"])) or root/"review")
    monkeypatch.setattr(vqa_review,"resolve_vqa_product",lambda root,inputs,exact: root/"vqa-input")
    monkeypatch.setattr(vqa_review,"build_vqa_review",lambda root,product: seen.append(("vqa",product)) or root/"vqa-report")
    result=diagnostic_cli.run_diagnostic(tmp_path,args,parser)
    assert list(result)==["population","eligibility","geometry","angular-all","review-all","vqa"]
    assert seen[0]==("input","v1") and seen[-3:]==[("angular","all"),("review","all"),("vqa",tmp_path/"vqa-input")]

def test_unsplit_rejects_test_partition(tmp_path,monkeypatch):
    from opensarship import unsplit_inputs
    parser=argparse.ArgumentParser()
    parser.add_argument("--split-version")
    diagnostic_cli.add_diagnostic_arguments(parser)
    args=parser.parse_args(["--diagnostic","all","--enhancement-version","v1","--split","test"])
    monkeypatch.setattr(unsplit_inputs,"build_unsplit_inputs",lambda *a: pytest.fail("unexpected input construction"))
    with pytest.raises(SystemExit): diagnostic_cli.run_diagnostic(tmp_path,args,parser)
