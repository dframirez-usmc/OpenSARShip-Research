from pathlib import Path
import json
import pandas as pd
import pytest
from opensarship import source_taxonomies as t
from opensarship import taxonomy as old
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def policy():return t.load_source_taxonomy(ROOT)

@pytest.mark.parametrize('raw,code,status',[('0',0,'parsed'),('075',75,'parsed'),('255.0',255,'parsed'),('112',112,'parsed'),('NaN',None,'missing'),('256',None,'out_of_range'),('1.5',None,'invalid'),('-1',None,'out_of_range')])
def test_raw_byte(raw,code,status):assert t.parse_ais_byte(raw)==(code,status)

@pytest.mark.parametrize('raw,semantic,modern,status',[('75',70,70,'reserved_detail'),('76',70,70,'reserved_detail'),('85',80,80,'reserved_detail'),('45',40,40,'reserved_detail'),('65',60,60,'reserved_detail'),('38',None,None,'unassigned_or_reserved'),('01',None,None,'unassigned_or_reserved'),('90',None,None,'generic_insufficient'),('104',None,None,'regional_reserved'),('222',None,None,'future_reserved'),('33',33,None,'assigned'),('72',70,70,'assigned')])
def test_historical_not_current_lookup(policy,raw,semantic,modern,status):
    a=t.interpret_ais(policy,raw)
    assert a['historical']['semantic_code']==semantic and a['historical']['modern_equivalent']==modern and a['status']==status
    assert a['raw_byte']==int(raw)
    if raw=='75':assert a['literal_current_lookup_not_historical']['type']=='Bulk carrier'


def test_full_codebook_and_provider_mapping(policy):
    assert len(policy['historical_ais_codes'])==len(policy['current_ais_codes'])==256
    assert set(old.load_taxonomy(ROOT)['mappings']['marinetraffic'])<=set(policy['mt_historical_label_mapping'])
    a=t.interpret_mt(policy,'Bulk Carrier','Bulk Carrier');assert a['grouped_id']==4 and a['original_numeric_id'] is None
    b=t.interpret_mt(policy,'Hopper Dredger','Hopper Dredger');assert b['grouped_id']==13 and b['mapping_kind']=='broader' and b['classification']['type']=='Hopper Dredger'
    c=t.interpret_mt(policy,'High Speed Craft','High Speed Craft');assert c['grouped_id'] is None and set(c['candidate_grouped_ids'])=={23,904}
    assert not t.interpret_mt(policy,'Other','Other')['informative']
    assert not t.interpret_mt(policy,'Reserved','Reserved')['informative']
    assert t.interpret_mt(policy,'New vendor type','New vendor type')['classification']['type']=='New vendor type'


def tables(specs):
    obs=[];imgs=[];lp=old.load_taxonomy(ROOT)
    for i,(raw,mt,mmsi,imo,conflict) in enumerate(specs):
        oid=f'o{i}';code,_=t.parse_ais_byte(raw);code=code if code is not None and code<100 else None
        obs.append(dict(observation_id=oid,scene_id=f'scene_{i}',xml_record_id=f'xml{i}',dataset='OpenSARShip-1',canonical_observation_id=f'canonical{i}',vessel_candidate_group_id='vessel1',ais_ship_type_code=code,ais_ship_type_group=lp['ais_code_to_label'].get(str(code)),mt_elaborated_type=mt,patch_filename_ship_type='Other Type',identity_mmsi=mmsi,identity_imo=imo,flag_has_identity_evidence=bool(mmsi or imo),flag_identity_conflict=conflict,data_take_group_id=f'dt{i}',sar_datetime_utc=pd.Timestamp('2015-01-01',tz='UTC'),**{old.RAW_AIS:raw,old.RAW_MT:mt}))
        imgs.append(dict(observation_id=oid,image_id=f'i{i}',image_representation='Patch',filename_ship_type='Other Type'))
    return pd.DataFrame(obs),pd.DataFrame(imgs)


def run(policy,specs):
    obs,imgs=tables(specs);return t.build_source_records(policy,old.load_taxonomy(ROOT),obs,imgs)


def test_identity_before_crosswalk(policy):
    records,d=run(policy,[('0','Other','123',None,False),('70','Bulk Carrier','123',None,False),('71','Bulk Carrier','123',None,False)])
    r=records[0];a=r['completed']['ais'];m=r['completed']['marinetraffic']
    assert a['classification']['modern_equivalent_code']==70 and a['provenance']=='same_vessel_observed_donors'
    assert m['classification']['type']=='Bulk Carrier' and m['provenance']=='same_vessel_observed_donors'
    assert a['donor_observation_ids']==['o1','o2'] and a['donor_data_take_count']==2
    assert r['source_taxonomies']['ais']['raw_byte']==0 and r['source_taxonomies']['marinetraffic']['historical_label']=='Other'
    assert d['same_vessel_holdout']['ais']['agreement']==2


def test_conflict_does_not_suppress_observed_or_use_majority(policy):
    records,_=run(policy,[('0',None,'123',None,False),('70','Bulk Carrier','123',None,False),('80','Crude Oil Tanker','123',None,False),('70','Bulk Carrier','123',None,False)])
    assert records[0]['completed']['ais']['classification'] is None
    assert records[0]['completed']['marinetraffic']['classification'] is None
    assert records[0]['identity_review']['ais']=='donor_label_conflict'
    r,_=run(policy,[('70','Chemical Tanker',None,None,False)])
    assert r[0]['source_disagreement']['legacy_family_disagreement']
    assert r[0]['completed']['ais']['classification']['type']=='Cargo'
    assert r[0]['completed']['marinetraffic']['classification']['type']=='Chemical Tanker'


def test_transitive_donor_and_identity_conflict_guards(policy):
    for specs in [[('0',None,'123',None,False),('70','Cargo','456',None,False)], [('0',None,'123',None,False),('70','Cargo','123',None,True)], [('0',None,None,None,False),('70','Cargo','123',None,False)]]:
        r,_=run(policy,specs);assert r[0]['completed']['ais']['classification'] is None


def test_crosswalk_no_circular_and_not_observed_code(policy):
    r,_=run(policy,[('104','Container Ship',None,None,False),('70',None,None,None,False),('0','Other',None,None,False)])
    assert r[0]['source_taxonomies']['ais']['raw_byte']==104 and r[0]['source_taxonomies']['ais']['regional_interpretation_todo']
    assert r[0]['completed']['ais']['classification']['modern_equivalent_code']==76 and r[0]['completed']['ais']['provenance']=='cross_standard_translation'
    assert r[0]['completed']['ais']['classification']['historical_semantic_code'] is None
    assert r[1]['completed']['marinetraffic']['classification']['grouped_type_id']==7
    assert r[2]['completed']['ais']['classification'] is None and r[2]['completed']['marinetraffic']['classification'] is None


def test_no_operational_ais_propagation(policy):
    r,_=run(policy,[('0',None,'123',None,False),('32',None,'123',None,False)])
    assert r[0]['identity_review']['ais']=='nonstatic_or_unmapped_donor'
    assert r[0]['completed']['ais']['classification'] is None


def test_publish_and_read(tmp_path,policy):
    from opensarship.preparation import REFERENCE
    r,d=run(policy,[('70','Other',None,None,False),('0','Container Ship',None,None,False)])
    ref=tmp_path/REFERENCE;ref.parent.mkdir(parents=True);v={'counts':{'observations':2,'images':2},**{k:{'sha256':k} for k in t.FINGERPRINTS}};ref.write_text(json.dumps(v))
    provenance={'source_fingerprints':{k:k for k in t.FINGERPRINTS},'reference_sha256':old.json_digest(v),'taxonomy_policy_sha256':old.json_digest(policy)}
    path,summary=t.write_source_labels(tmp_path,r,policy,provenance,d)
    assert summary['observations']==2 and summary['images']==2 and summary['products']==2
    assert path.name=='v0.2.2' and (path/'taxonomy_numeric_crosswalk.csv').is_file()
    assert t.write_source_labels(tmp_path,r,policy,provenance,d)[0]==path
    df=t.load_vessel_taxonomy_labels(tmp_path);assert df.ais_taxonomy_code.tolist()==[70,76]
    assert df.marinetraffic_taxonomy_code.tolist()==[7,10]
    (path/'custom.json').write_text('user added')
    with pytest.raises(FileExistsError):t.write_source_labels(tmp_path,r,policy,provenance,d)
    with pytest.raises(ValueError,match='manifest differs'):t.load_vessel_taxonomy_labels(tmp_path)

def test_category_only_completion_and_compatibility(policy):
    r,_=run(policy,[('33',None,None,None,False),('75','Bulk Carrier',None,None,False),('70','Tanker',None,None,False)])
    m=r[0]['completed']['marinetraffic'];assert m['classification']['category']=='Special Craft' and m['classification']['grouped_type_id'] is None
    assert m['hierarchy_path']==['Special Craft']
    assert r[1]['source_disagreement']['standard_crosswalk_comparable'] and not r[1]['source_disagreement']['standard_crosswalk_disagreement']
    assert r[2]['source_disagreement']['standard_crosswalk_disagreement']
    assert r[1]['completed']['ais']['classification']['modern_equivalent_code']==70


def test_one_direction_cross_from_identity_candidate(policy):
    r,_=run(policy,[('0',None,'123',None,False),('0','Container Ship','123',None,False)])
    a=r[0]['completed']['ais'];m=r[0]['completed']['marinetraffic']
    assert m['provenance']=='same_vessel_observed_donors'
    assert a['provenance']=='cross_standard_translation' and a['input_provenance']=='same_vessel_observed_donors'
    assert a['donor_observation_ids']==['o1'] and a['classification']['modern_equivalent_code']==76
