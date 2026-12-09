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
