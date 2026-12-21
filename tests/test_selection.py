"""Regression tests for v0.20 randomized multilabel leakage-group splitting."""
from collections import defaultdict
import pytest
from opensarship.stratified_split import Groups, assign_groups

def test_group_stratified_reproducible_class_reservation():
    component={"a":"g1","aa":"g1","b":"g2","c":"g3","d":"g4","rare":"g5"}
    labels={k:{("ais_taxonomy_type","cargo")} for k in ("a","aa","b")}
    labels.update({k:{("marinetraffic_taxonomy_type","tanker")} for k in ("c","d")})
    labels["rare"]={("ais_taxonomy_type","rare")}
    a,report=assign_groups(component,labels,seed=42,test_fraction=.33)
    b,_=assign_groups(dict(reversed(list(component.items()))),labels,seed=42,test_fraction=.33)
    assert a==b and a["a"]==a["aa"] and a["rare"]=="train"
    assert {r["status"] for r in report["classes"]}=={"both","single_protected_group"}
    assert all(r["train"] for r in report["classes"])
    assert len({a[k] for k in ("a","aa","b")})==2
    assert len({a[k] for k in ("c","d")})==2

def test_transitive_donor_and_content_links_including_omitted_intermediary():
    g=Groups(["a","omitted","b","c","d"])
    g.union("a","omitted");g.union("omitted","b")
    g.witnesses([("sha","b"),("sha","c")],lambda x:x[0],lambda x:x[1])
    assert g.find("a")==g.find("c")!=g.find("d")
    mapping={k:g.find(k) for k in ("a","b","c","d")}
    a,_=assign_groups(mapping,{},seed=3,test_fraction=.25)
    assert a["a"]==a["b"]==a["c"]!=a["d"]
    with pytest.raises(ValueError,match="Unknown leakage endpoint"):
        g.union("a","unknown")

def test_impossible_nonempty_split_rejected():
    with pytest.raises(ValueError,match="Fewer than two"):
        assign_groups({"a":"g","b":"g"},{})
    with pytest.raises(ValueError,match="No valid nonempty"):
        assign_groups({"a":"g1","b":"g2"},{"a":{("class","x")},"b":{("class","y")}})
