from pathlib import Path
import json
from copy import deepcopy
import pandas as pd
import pytest
from opensarship import observation_reconstruction as r
from opensarship import source_taxonomies as tax
from opensarship import taxonomy as io

ROOT=Path(__file__).resolve().parents[1]


def sample(oid, take, length, *, mmsi='123', imo=None, conflict=False, group='v1', year=2015):
    return {'observation_id':oid,'data_take_group_id':take,'identity_mmsi':mmsi,'identity_imo':imo,
            'flag_has_identity_evidence':bool(mmsi or imo),'flag_identity_conflict':conflict,
            'vessel_candidate_group_id':group,'sar_datetime_utc':f'{year}-01-01T00:00:00+00:00',
            'ais_length_m':length,'ais_width_m':None,'mt_year_built':None}


def objects(rs):return {x['observation_id']:'ship_candidate_not_independently_verified' for x in rs}


def test_static_independent_take_consensus_and_provenance():
    target=sample('a','t0',None);b=sample('b','t1',100);c=sample('c','t2',101);d=sample('d','t1',100)
    rs=[target,b,c,d];v,status=r.static_candidate(target,rs,'ais_length_m',objects(rs))
    assert status=='filled' and v['value']==100.5 and v['donor_data_take_count']==2
    assert v['donor_support']=='multiple_independent_takes'
    assert [x['observation_id'] for x in v['donors']]==['b','c','d']
    assert v['donor_min']==100 and v['donor_max']==101 and not v['ground_truth_verified']
    assert target['ais_length_m'] is None


def test_single_other_take_accepted_but_recipient_take_excluded():
    a=sample('a','t0',None);b=sample('b','t0',100);c=sample('c','t1',100);d=sample('d','t1',100)
    rs=[a,b,c,d];v,status=r.static_candidate(a,rs,'ais_length_m',objects(rs))
    assert status=='filled' and v['donor_support']=='single_independent_take' and v['donor_data_take_count']==1
    assert {x['observation_id'] for x in v['donors']}=={'c','d'}
    assert r.static_candidate(a,[a,b],'ais_length_m',objects([a,b]))==(None,'insufficient_independent_donor_takes')
    d['ais_length_m']=130
    assert r.static_candidate(a,rs,'ais_length_m',objects(rs))==(None,'donor_value_conflict')


def test_conflicting_measurements_abstain():
    rs=[sample('a','t0',None),sample('b','t1',100),sample('c','t2',130)]
    assert r.static_candidate(rs[0],rs,'ais_length_m',objects(rs))==(None,'donor_value_conflict')


def test_direct_identity_not_transitive_or_contradictory():
    a=sample('a','t0',None,imo='1234567');b=sample('b','t1',100,imo='4567890');c=sample('c','t2',100,mmsi='456')
    assert not r.direct_identity(a,b) and not r.direct_identity(a,c)
    rs=[a,b,c];assert r.static_candidate(a,rs,'ais_length_m',objects(rs))[0] is None
    c['flag_identity_conflict']=True
    assert r.static_candidate(a,rs,'ais_length_m',objects(rs))[1]=='identity_unavailable_or_conflict'


def test_year_and_impossible_geometry_screening():
    a=sample('a','t0',None,year=2015);b=sample('b','t1',100,year=2016);c=sample('c','t2',100,year=2016)
    b['mt_year_built']=c['mt_year_built']=2016
    assert r.static_candidate(a,[a,b,c],'mt_year_built',objects([a,b,c]))[0] is None
    b['ais_width_m']=101;assert r.valid_value(b,'ais_length_m') is None
    b['mt_year_built']=c['mt_year_built']=2010
    assert r.static_candidate(a,[a,b,c],'mt_year_built',objects([a,b,c]))[0]['value']==2010


def make_inputs():
    policy=tax.load_source_taxonomy(ROOT); obs=[]; im=[]; char=[]; elig=[]; taxa=[]
    specs=[('a','t0',None,'0',None),('b','t1',100,'70','Bulk Carrier'),('c','t2',101,'70','Bulk Carrier'),('d','t3',20,'0','Platform'),('e','t4',30,'0','Heavy Lift Vessel'),('f','t5',30,'70','Cargo')]
    for oid,take,length,code,mt in specs:
        o=sample(oid,take,length,group='v1' if oid in 'abc' else 'v'+oid)
        o.update({k:o.get(k) for k in r.STATIC_FIELDS})
        o.update({k:o.get(k) for k in r.PRODUCT_FIELDS})
        o.update(scene_id='scene_'+oid,dataset='OpenSARShip-1',product_type='GRD',polarization_code='DV',xml_record_id='xml_'+oid,
                 canonical_observation_id='canon_'+oid,split_group_acquisition_id=take,split_group_vessel_id=o['vessel_candidate_group_id'],split_group_id='strict',sar_manual_length_m=30)
        obs.append(o);iid='i'+oid
        i=dict(image_id=iid,observation_id=oid,source_image_id=iid,scene_id=o['scene_id'],xml_record_id=o['xml_record_id'],dataset=o['dataset'],source_dataset=o['dataset'],image_representation='Patch',resolved_polarization=None,content_status='not_applicable',source_image_link_status='source_inventory',file_sha256='a'*64,relative_path=f'{o["scene_id"]}/Patch/a.tif')
        im.append(i); area=1 if oid=='f' else 16
        char.append(dict(image_id=iid,observation_id=oid,source_image_id=iid,image_width_px=1 if area==1 else 4,image_height_px=1 if area==1 else 4,image_area_px=area,image_channel_count=1,native_dtype='uint8',decode_status='ok',source_hash_status='match',flag_all_zero=False,nonfinite_value_count=0))
        elig.append(dict(image_id=iid,flag_research_excluded=oid=='f',research_exclusion_reason='single_pixel_image' if oid=='f' else ''))
        a=tax.interpret_ais(policy,code,int(code),None);m=tax.interpret_mt(policy,mt,mt)
        taxa.append(dict(observation_id=oid,scene_id=o['scene_id'],xml_record_id=o['xml_record_id'],canonical_observation_id=o['canonical_observation_id'],vessel_candidate_group_id=o['vessel_candidate_group_id'],source_taxonomies={'ais':a,'marinetraffic':m},completed={'ais':tax.original_view('ais',a),'marinetraffic':tax.original_view('marinetraffic',m)},source_disagreement={},source_labels={'image_annotations':[{'image_ids':[iid]}]}))
    return [pd.DataFrame(obs),pd.DataFrame(im),pd.DataFrame(char),pd.DataFrame(elig),taxa,
            pd.DataFrame(columns=['observation_id_a','observation_id_b','evidence_type','evidence_value']),
            pd.DataFrame(columns=['observation_id_a','observation_id_b']),pd.DataFrame(columns=['observation_id_a','observation_id_b']),policy]


def test_reconstruction_conservation_and_task_cohorts():
    inputs=make_inputs();result=r.build_reconstruction(*inputs);recs={x['observation_id']:x for x in result['records']}
    assert result['summary']['images']==6 and result['summary']['observations']==6
    a=recs['a'];assert a['classification_availability']=='neither' and a['task_candidates']['sar_manual_length_observed']
    assert a['static_attributes']['ais_length_m']['completed']['value']==100.5 and not a['task_candidates']['ais_length_m_observed']
    assert a['task_candidates']['ais_length_m_completed']
    assert recs['d']['object_status']=='reported_non_vessel' and not recs['d']['task_candidates']['mt_class_completed']
    assert recs['e']['rough_ais_candidate']['assigned_ais_code'] is None
    assert not recs['f']['native_patch_candidate'] and not recs['f']['task_candidates']['ais_class_completed']
    assert result['summary']['cohorts']['classification_neither']==1 and not result['summary']['split_assignments_changed']
    assert result['summary']['classification_neither_observation_attribute_availability']['sar_manual_length_m']==1


def test_orphan_and_wrong_taxonomy_image_rejected():
    inputs=make_inputs();inputs[1].loc[0,'source_image_id']='ib'
    with pytest.raises(ValueError,match='cross-observation'):r.build_reconstruction(*inputs)
    inputs=make_inputs();inputs[4][0]['source_labels']['image_annotations'][0]['image_ids']=['ib']
    with pytest.raises(ValueError,match='membership'):r.build_reconstruction(*inputs)


def test_publication_immutable_and_reader_integrity(tmp_path,monkeypatch):
    result=r.build_reconstruction(*make_inputs())
    from opensarship.preparation import REFERENCE
    ref={'counts':{'observations':6,'images':6}};p=tmp_path/REFERENCE;p.parent.mkdir(parents=True);p.write_text(json.dumps(ref))
    taxonomy_manifest={'test':'mock'};monkeypatch.setattr(r,'_read_taxonomy',lambda root:([],{},taxonomy_manifest))
    provenance={'reference_sha256':io.json_digest(ref),'taxonomy_manifest_sha256':io.json_digest(taxonomy_manifest)}
    path,_=r.write_reconstruction(tmp_path,result,provenance)
    assert len(r.load_observation_reconstruction(tmp_path))==6
    assert r.write_reconstruction(tmp_path,result,provenance)[0]==path
    (path/'summary.json').write_text('{}')
    with pytest.raises(ValueError,match='manifest differs'):r.load_observation_reconstruction(tmp_path)
    with pytest.raises(FileExistsError):r.write_reconstruction(tmp_path,result,provenance)


def test_select_images_and_vessel_variation(tmp_path,monkeypatch):
    result=r.build_reconstruction(*make_inputs())
    assert result['summary']['static_variation_by_vessel_group']['ais_length_m']['multi_take_groups']==1
    from opensarship.preparation import REFERENCE
    ref={'counts':{'observations':6,'images':6}};p=tmp_path/REFERENCE;p.parent.mkdir(parents=True);p.write_text(json.dumps(ref))
    manifest={'test':'mock'};monkeypatch.setattr(r,'_read_taxonomy',lambda root:([],{},manifest))
    r.write_reconstruction(tmp_path,result,{'reference_sha256':io.json_digest(ref),'taxonomy_manifest_sha256':io.json_digest(manifest)})
    df=r.select_reconstructed_images(tmp_path,representation='Patch',task='sar_manual_length_observed')
    assert set(df.observation_id)=={'a','b','c','e'}
    assert df.dataset_relative_path.str.startswith('OpenSARShip_1/').all()
    assert len(r.select_reconstructed_images(tmp_path,include_excluded=True))==6
    with pytest.raises(ValueError,match='Unknown task'):r.select_reconstructed_images(tmp_path,task='not_a_task')
