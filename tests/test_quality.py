import itertools
import pandas as pd
from opensarship.quality import WEIGHTS, metadata_quality

def test_score_exhaustive_original_equivalence():
    d=pd.DataFrame(list(itertools.product([False,True],repeat=len(WEIGHTS))),columns=list(WEIGHTS))
    q=metadata_quality(d)
    old=(4*d.eligible_ais_geometry.astype(int)+4*d.eligible_mt_geometry.astype(int)+2*d.eligible_ais_class.astype(int)+2*d.eligible_mt_original.astype(int)+2*d.flag_test_length_agreement.astype(int)+2*d.flag_test_width_agreement.astype(int)+2*d.flag_test_identity_accepted.astype(int)+2*d.flag_test_high_quality_metadata.astype(int)-2*d.flag_test_known_interference.astype(int)-2*d.flag_review_mt_geometry.astype(int))
    assert q.test_metadata_quality_score_legacy.eq(old).all()
    assert q.test_metadata_quality_score.eq((old//2).clip(0,10)).all()
    assert q.test_metadata_quality_score.min()==0 and q.test_metadata_quality_score.max()==10
