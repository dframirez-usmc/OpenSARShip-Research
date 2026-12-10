import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from release_series import series, legacy, marker, matching_issue

@pytest.mark.parametrize("version,expected",[("0.14.0","v0.14"),("0.14.7.post2","v0.14"),("1.0.0","v1.0"),("1.2.3","v1.2")])
def test_series(version,expected):
    assert series(version)==expected

@pytest.mark.parametrize("version",["0.014.0","v0.14.0","0.14","0.14.0 arbitrary","0.14.0.post"])
def test_invalid(version):
    with pytest.raises(ValueError):
        series(version)

def test_issue_matching():
    item={"number":6,"body":marker("0.14.0"),"state":"closed"}
    assert matching_issue("0.14.2.post1",[item,dict(item,pull_request={})])==6
    assert matching_issue("0.15.0",[item]) is None
    with pytest.raises(ValueError):
        matching_issue("0.14.0",[item,dict(item,number=7)])
    assert legacy("0.13.7") and not legacy("0.14.0")
