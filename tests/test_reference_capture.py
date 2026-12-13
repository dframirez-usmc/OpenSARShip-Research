import sys
from pathlib import Path
import pandas as pd
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from opensarship.reference_capture import digest_rows, compare_reference


def test_portable_reference_digest():
    a=pd.DataFrame({'id':['a','b'],'label':['VV','VH'],'filepath':['D:/data/a','D:/data/b']})
    cols=['id','label']
    original=digest_rows(a,cols,['id'])
    b=a.iloc[::-1].copy(); b['filepath']=['/tmp/b','/tmp/a']
    assert digest_rows(b,cols,['id'])==original
    b.loc[b.id.eq('a'),'label']='VH'
    assert digest_rows(b,cols,['id'])!=original
    with pytest.raises(ValueError,match='Duplicate reference key'):
        digest_rows(pd.concat([a,a]),cols,['id'])


def test_compare_reference_detects_semantic_change_not_receipt_hash():
    keys=['schema','reference_profile','counts','file_inventory','image_associations','observation_groups','research_eligibility']
    a={k:1 for k in keys}; a['evidence']={'audit_sha256':'a'}
    b={**a,'evidence':{'audit_sha256':'b'}}
    assert compare_reference(a,b)==[]
    b['image_associations']=2
    assert compare_reference(a,b)==['image_associations']


def test_snapshot_manifest_crosschecks_images_and_keeps_shape_mismatch(monkeypatch):
    import opensarship.reference_capture as cr
    rows=[('a','a','Patch_Uint8','not_applicable'),('b','a','Standalone_Uint8','shape_mismatch_review')]
    obs=pd.DataFrame([{k:'obs' if k=='observation_id' else 'group' for k in cr.GROUP_COLUMNS}]); obs['scene_id']='scene'; obs['xml_record_id']='xml'
    im=pd.DataFrame([dict(image_id=i,source_image_id=src,image_representation=rep,content_status=content,observation_id='obs',xml_record_id='xml',resolved_polarization='VV',file_sha256='a'*64,source_image_link_status='metadata_supported_candidate' if rep=='Standalone_Uint8' else 'source_inventory') for i,src,rep,content in rows])
    char=pd.DataFrame(dict(image_id=im.image_id,decode_status='ok',source_hash_status='match',image_area_px=[100,81],flag_gray_low_information=False))
    a=[]
    for i,src,rep,content in rows:
        r=dict.fromkeys(set(cr.FILE_COLUMNS+cr.LINK_COLUMNS),'')
        r.update(dataset='OpenSARShip-1',original_relative_path=i+'.tif',proposed_relative_path=i+'.tif',size_bytes='100',sha256='a'*64,file_kind='image',original_image_id=i,original_source_image_id=src,observation_id='obs',xml_record_id='xml',scene_id='scene',representation=rep,resolved_polarization='VV',content_status=content,status='unchanged')
        a.append(r)
    a=pd.DataFrame(a)
    expected=dict(files=2,images=2,observations=1,xml_files=0,readme_files=0,source_images=1,standalone_jpegs=1,eligible_images=2,excluded_images=0,eligible_observations=1,shape_mismatch_jpegs=1,shape_mismatch_excluded=0,data_take_groups=1,canonical_candidate_groups=1,vessel_candidate_groups=1,strict_split_groups=1,native_decode_ok=2,verified_source_hashes=2)
    monkeypatch.setattr(cr,'expected_counts',lambda profile:expected)
    result=cr.snapshot_manifest(a,obs,im,char,profile='standardized_consolidated')
    assert result['counts']==expected
    monkeypatch.setattr(cr,'expected_counts',lambda profile:{**expected,'observations':99})
    with pytest.raises(ValueError,match='Reference population differs'):
        cr.snapshot_manifest(a,obs,im,char,profile='standardized_consolidated')
    assert cr.snapshot_manifest(a,obs,im,char,profile='standardized_consolidated',strict_counts=False)['counts']==expected
    im.loc[1,'source_image_id']='b'
    with pytest.raises(ValueError,match='checkpoint disagree'):
        cr.snapshot_manifest(a,obs,im,char,profile='standardized_consolidated',strict_counts=False)


def test_catalog_eligible_observation_can_have_only_rendered_representations():
    from opensarship.reference_capture import expected_counts
    from opensarship.image_eligibility import image_eligibility
    rows=[]
    for i,rep in enumerate(['Patch','Patch_Cal','Patch_Uint8','Patch_Uint8','Standalone_Uint8','Standalone_Uint8','Patch_RGB','Patch_RGB']):
        rows.append(dict(image_id=str(i),observation_id='same_observation',image_representation=rep,source_image_id=str(i),resolved_polarization='VV',content_status='low_information' if rep=='Standalone_Uint8' else 'not_applicable',source_image_link_status='source_inventory'))
    images=pd.DataFrame(rows)
    char=pd.DataFrame(dict(image_id=images.image_id,decode_status='ok',source_hash_status='match',image_area_px=[1]*6+[875*656]*2,flag_gray_low_information=False))
    eligible=image_eligibility(images,char).merge(images[['image_id','observation_id']],on='image_id')
    assert eligible.flag_research_excluded.sum()==6
    assert eligible.loc[~eligible.flag_research_excluded,'observation_id'].nunique()==1
    assert expected_counts('standardized_consolidated')['eligible_observations']==15697
    assert expected_counts('standardized_consolidated')['excluded_images']==6
