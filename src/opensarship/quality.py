"""Metadata quality is an annotation preference, not ground-truth validation."""
import pandas as pd

WEIGHTS = {
    'eligible_ais_geometry': 2, 'eligible_mt_geometry': 2,
    'eligible_ais_class': 1, 'eligible_mt_original': 1,
    'flag_test_length_agreement': 1, 'flag_test_width_agreement': 1,
    'flag_test_identity_accepted': 1, 'flag_test_high_quality_metadata': 1,
    'flag_test_known_interference': -1, 'flag_review_mt_geometry': -1,
}

def metadata_quality(frame: pd.DataFrame) -> pd.DataFrame:
    """Return bounded integer score and unclipped legacy 2-point score.

    Divide original weights by two, then floor at zero. Preserve the raw
    score for the optimization objective, so the published policy is unchanged.
    Missing flags receive no reward or penalty (upstream validates flags).
    """
    raw=sum(frame[c].fillna(False).astype(int)*w for c,w in WEIGHTS.items())
    return pd.DataFrame({'test_metadata_quality_score':raw.clip(0,10).astype(int),
                         'test_metadata_quality_score_legacy':(2*raw).astype(int)},index=frame.index)
