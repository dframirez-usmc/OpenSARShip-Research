import pytest
from opensarship.products import parse_sentinel1_product

def test_grd_and_slc_product_parsing():
    grd=parse_sentinel1_product('S1A_IW_GRDH_1SDV_20160429T102500_20160429T102529_011035_010C9B_82F0_(1)')
    assert grd['scene_parse_success'] and grd['scene_name_normalized']
    assert grd['product_type']=='GRD' and grd['expected_polarizations']==('VV','VH')
    assert grd['acquisition_duration_sec']==29
    slc=parse_sentinel1_product('S1A_IW_SLC__1SDH_20160429T102500_20160429T102529_011035_010C9B_82F0')
    assert slc['product_type']=='SLC' and slc['expected_polarizations']==('HH','HV')
    assert not parse_sentinel1_product('invalid')['scene_parse_success']
