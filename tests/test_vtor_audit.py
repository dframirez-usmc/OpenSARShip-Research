"""Verify exact roster membership and source ownership."""
import pandas as pd
import pytest

from opensarship import vtor_build as audit, pipeline, omitted_observations
from test_vtor_vessel import make_parents, example


def test_read_only_parents_and_roster(tmp_path, monkeypatch):
    f = example()
    parents = make_parents(tmp_path, f)
    monkeypatch.setattr(pipeline, "load_tables", lambda *a: dict(
        df_compiled=pd.DataFrame(f[0]), df_compiled_images=pd.DataFrame(f[1])))
    monkeypatch.setattr(omitted_observations, "load_omissions",
                        lambda *a: (tmp_path, pd.DataFrame(f[8]), pd.DataFrame(f[9])))
    assert audit.check_roster(tmp_path, parents.structural, None)["targets"] == 2
    f[1][0]["observation_id"] = "1"
    with pytest.raises(ValueError, match="association"):
        audit.check_roster(tmp_path, parents.structural, None)
