import pandas as pd
from opensarship.image_eligibility import image_eligibility


def test_policy_preserves_physical_catalog_and_requires_alternate():
    rows=[('t','a','Patch_Uint8','t','VV','not_applicable','source_inventory'),
          ('j','a','Standalone_Uint8','t','VV','shape_mismatch_review','metadata_supported_candidate'),
          ('tiny','b','Patch_Uint8','tiny','VH','not_applicable','source_inventory'),
          ('low','b','Standalone_Uint8','tiny','VH','low_information','metadata_supported_candidate'),
          ('review','a','Standalone_Uint8','t','VV','native_similarity_review','metadata_supported_candidate'),
          ('bad','b','Standalone_Uint8','tiny','VH','shape_mismatch_review','metadata_supported_candidate')]
    images=pd.DataFrame(rows,columns=['image_id','observation_id','image_representation','source_image_id','resolved_polarization','content_status','source_image_link_status'])
    c=pd.DataFrame(dict(image_id=images.image_id,decode_status='ok',source_hash_status='match',image_area_px=[100,81,1,1,100,100],flag_gray_low_information=[False,False,True,True,False,False]))
    p=image_eligibility(images,c).set_index('image_id')
    assert len(p)==len(images)
    assert set(p.index[p.flag_research_excluded])=={'tiny','low'}
    assert not p.loc['j','flag_research_excluded']
    assert not p.loc['bad','flag_research_excluded']
    assert p.loc['low','research_exclusion_reason']=='single_pixel_image'
    assert p.loc['j','alternate_source_image_id']=='t'
    assert p.loc['bad','flag_shape_mismatch_no_valid_alternate']
    assert not p.loc['review','flag_research_excluded']
    c.loc[c.image_id.eq('t'),'decode_status']='failed'
    result=image_eligibility(images,c).set_index('image_id')
    assert not result.loc['j','flag_research_excluded']
    assert result.loc['j','flag_shape_mismatch_no_valid_alternate']
    assert result.loc['t','flag_research_excluded']
