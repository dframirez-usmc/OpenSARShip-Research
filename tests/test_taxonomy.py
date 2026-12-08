from pathlib import Path
import json
import pandas as pd
import pytest
from opensarship import taxonomy as t
from opensarship.pipeline import _INVENTORY_LOG_ONLY_TRANSITION, _INVENTORY_LOG_ONLY_CRLF_TRANSITION, _fingerprint, checkpoint_identity_matches
from opensarship.runtime import timed_operation

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def policy(): return t.load_taxonomy(ROOT)


def decide(policy,ais,mt,*annotations):
    return t.resolve(t.map_label(policy,'ais',ais),t.map_label(policy,'marinetraffic',mt),
                     [t.map_label(policy,'filename',x) for x in annotations])


def test_policy_valid_and_full_historical_vocabulary(policy):
    assert len(policy['mappings']['marinetraffic'])==101
    assert len(policy['ais_code_to_label'])==100
    assert policy['ais_code_to_label']['70']=='Cargo'
    assert policy['ais_code_to_label']['32']=='Towing'
    assert len([k for k,v in policy['nodes'].items() if v['parent'] is None])==12

@pytest.mark.parametrize('ais,mt,family,typ,sub,status',[
    ('Cargo','Ore Carrier','cargo','cargo/bulk_carrier','cargo/bulk_carrier/ore_carrier','metadata_family_agreement'),
    ('Cargo','Cargo - Hazard A (Major)','cargo',None,None,'metadata_family_agreement'),
    ('Cargo','Tanker',None,None,None,'conflict_review'),
    ('Unknown','Bulk Carrier','cargo','cargo/bulk_carrier',None,'marinetraffic_family_only'),
    ('Tug',None,'tug_tow',None,None,'ais_family_only'),
    ('Unknown','Platform',None,None,None,'non_ship_reported'),
    ('Cargo','Platform',None,None,None,'conflict_review'),
    ('Unknown','Obo Carrier',None,None,None,'unresolved'),
    ('Tanker','Obo Carrier','tanker',None,None,'ais_family_only'),
    ('Passenger','Obo Carrier',None,None,None,'conflict_review'),
    ('Unknown','Fish Carrier','fishery_support','fishery_support/fish_carrier',None,'marinetraffic_family_only'),
    ('High speed craft','Passenger','passenger',None,None,'marinetraffic_family_only'),
    ('Unknown','High Speed Craft',None,None,None,'form_only'),
    ('Unknown','Unrecognized new provider type',None,None,None,'unmapped_review'),
    ('Dredging or underwater ops','Hopper Dredger','marine_works','marine_works/dredger','marine_works/dredger/hopper_dredger','metadata_family_agreement'),
])
def test_resolution(policy,ais,mt,family,typ,sub,status):
    r=decide(policy,ais,mt)
    assert (r['family_id'],r['type_id'],r['subtype_id'],r['family_status'])==(family,typ,sub,status)
    assert r['ground_truth_verified'] is False


def test_filename_not_independent_vote(policy):
    a=decide(policy,'Cargo','Tanker','Cargo','Cargo','Cargo')
    assert a['family_id'] is None and a['family_status']=='conflict_review'
    b=decide(policy,None,None,'Fishing')
    assert b['family_id'] is None
    c=decide(policy,'Cargo','Bulk Carrier','Tanker')
    assert 'source_annotation_family_disagreement' in c['review_reasons']
    assert c['family_id']=='cargo'


def test_forms_are_independent(policy):
    r=decide(policy,'High speed craft','Passenger')
    assert r['family_id']=='passenger' and r['reported_form']=='high_speed_craft'
    r=decide(policy,'High speed craft','Wing In Grnd')
    assert r['reported_form'] is None and r['form_status']=='conflict_review'


def tables():
    obs=pd.DataFrame([dict(observation_id='obs-a',scene_id='scene_a',xml_record_id='record-1',dataset='OpenSARShip-1',
        canonical_observation_id='canonical-1',vessel_candidate_group_id='vessel-1',ais_ship_type_code=70,ais_ship_type_group='Cargo',
        mt_elaborated_type='Ore Carrier',patch_filename_ship_type='Cargo',
        **{t.RAW_AIS:'070',t.RAW_MT:' Ore Carrier '})])
    images=pd.DataFrame([dict(observation_id='obs-a',image_id='img1',image_representation='Patch',filename_ship_type='Cargo'),
                         dict(observation_id='obs-a',image_id='img2',image_representation='Standalone_Uint8',filename_ship_type='Cargo'),
                         dict(observation_id='obs-a',image_id='img3',image_representation='Patch_RGB',filename_ship_type=pd.NA)])
    return obs,images


def test_records_preserve_sources_and_every_image(policy):
    obs,images=tables(); r=t.build_records(policy,obs,images)[0]
    assert r['source_labels']['ais']['raw_xml']=='070'
    assert r['source_labels']['ais']['code']==70
    assert r['source_labels']['marinetraffic']['raw_xml']==' Ore Carrier '
    assert r['source_labels']['marinetraffic']['provider_id'] is None
    assert {i for a in r['source_labels']['image_annotations'] for i in a['image_ids']}=={'img1','img2','img3'}
    assert {a['source'] for a in r['source_labels']['image_annotations']}=={'filename','jpeg_directory'}
    assert any(a['label'] is None for a in r['source_labels']['image_annotations'])
    assert r['harmonized']['subtype_id']=='cargo/bulk_carrier/ore_carrier'
    obs.loc[0,'ais_ship_type_code']=80
    r=t.build_records(policy,obs,images)[0]
    assert r['harmonized']['family_status']=='conflict_review'
    assert 'ais_code_label_inconsistent' in r['harmonized']['review_reasons']


def test_null_and_duplicate_guards(policy):
    obs,images=tables()
    obs.loc[0,'ais_ship_type_code']=pd.NA; obs.loc[0,'ais_ship_type_group']=pd.NA
    assert t.build_records(policy,obs,images)[0]['harmonized']['family_status']=='marinetraffic_family_only'
    with pytest.raises(ValueError,match='coverage mismatch'):
        t.build_records(policy,obs,pd.concat([images,images]))


def test_versioned_json_output_and_idempotency(tmp_path,policy):
    obs,images=tables(); records=t.build_records(policy,obs,images)
    final,summary=t.write_labels(tmp_path,records,policy,{'test':'reference'})
    manifest=json.loads((final/'manifest.json').read_text())
    assert summary['observations']==1 and summary['images']==3 and summary['products']==1
    assert set(manifest['files'])=={'products/scene_a.json','summary.json','taxonomy.json','source_crosswalk.json','ais_mt_crosswalk.json','review.json'}
    assert manifest['files']=={p:h for p,h in t._tree_hashes(final).items() if p!='manifest.json'}
    assert t.write_labels(tmp_path,records,policy,{'test':'reference'})[0]==final
    sentinel=final/'custom.json'; sentinel.write_text('user metadata')
    with pytest.raises(FileExistsError): t.write_labels(tmp_path,records,policy,{'test':'reference'})
    assert sentinel.read_text()=='user metadata'
    assert not (final.parent/'.write_lock').exists()
    assert not list(final.parent.glob('.stage-*'))


def test_unsafe_scene_id_is_rejected(tmp_path,policy):
    obs,images=tables(); obs.loc[0,'scene_id']='../escape'; records=t.build_records(policy,obs,images)
    with pytest.raises(ValueError,match='Unsafe scene'): t.write_labels(tmp_path,records,policy,{})
    assert not (tmp_path/'enhancements/metadata/vessel_taxonomy/v0.1.0').exists()


def test_log_only_compatibility():
    old,new=_INVENTORY_LOG_ONLY_TRANSITION
    assert _fingerprint(2)['inventory.py'] in {new,_INVENTORY_LOG_ONLY_CRLF_TRANSITION[1]}
    current={'phase':2,'source_code':{'inventory.py':new,'other':'same'},'options':{},'parent_hashes':{}}
    previous={**current,'source_code':{'inventory.py':old,'other':'same'}}
    assert checkpoint_identity_matches(previous,current)
    assert not checkpoint_identity_matches({**previous,'options':{'different':True}},current)
    assert not checkpoint_identity_matches({**previous,'source_code':{'inventory.py':old,'other':'different'}},current)
    assert not checkpoint_identity_matches(current,previous)
    assert not checkpoint_identity_matches({**previous,'phase':3},{**current,'phase':3})


def test_no_heartbeat_even_when_requested(capsys):
    from time import sleep
    with timed_operation('Test progress',interval=.001,heartbeat=True): sleep(.01)
    out=capsys.readouterr().out
    assert 'still running' not in out and 'Completed:' in out


def test_verified_label_reader(tmp_path,policy):
    obs,images=tables(); records=t.build_records(policy,obs,images)
    from opensarship.preparation import REFERENCE
    ref=tmp_path/REFERENCE; ref.parent.mkdir(parents=True)
    components=['file_inventory','image_associations','observation_groups','research_eligibility']
    d={'counts':{'observations':1,'images':3},**{k:{'sha256':k} for k in components}}
    ref.write_text(json.dumps(d))
    provenance={'source_fingerprints':{k:k for k in components},'reference_sha256':t.json_digest(d),'taxonomy_policy_sha256':t.json_digest(policy)}
    final,_=t.write_labels(tmp_path,records,policy,provenance)
    df=t.load_vessel_taxonomy_labels(tmp_path)
    assert df.observation_id.tolist()==['obs-a']
    assert df.taxonomy_family_id.tolist()==['cargo']
    assert df.taxonomy_subtype_id.tolist()==['cargo/bulk_carrier/ore_carrier']
    (final/'summary.json').write_text('{}')
    with pytest.raises(ValueError,match='manifest differs'): t.load_vessel_taxonomy_labels(tmp_path)


def test_public_generator_with_verified_input(tmp_path,policy,monkeypatch):
    from opensarship import preparation as prep
    obs,images=tables(); path=tmp_path/t.POLICY_PATH; path.parent.mkdir(parents=True); path.write_text(json.dumps(policy))
    ref=tmp_path/prep.REFERENCE; ref.parent.mkdir(parents=True)
    keys=['file_inventory','image_associations','observation_groups','research_eligibility']
    d={'schema':'opensarship-standardized-reference-v1','counts':{'observations':1,'images':3},**{k:{'sha256':k} for k in keys}}
    ref.write_text(json.dumps(d)); calls=[]
    def prepare(root,**kwargs): calls.append((root,kwargs)); return object()
    monkeypatch.setattr(prep,'require_finalized_dataset',prepare)
    monkeypatch.setattr(t,'load_tables',lambda cfg,phase,names:{'df_compiled':obs,'df_compiled_images':images})
    out,summary=t.generate_vessel_taxonomy(tmp_path,offline=True)
    assert calls[0][1]['offline'] is True and summary['observations']==1
    assert t.load_vessel_taxonomy_labels(tmp_path).taxonomy_family_id.tolist()==['cargo']
    assert t.generate_vessel_taxonomy(tmp_path,offline=True)[0]==out
    assert not (tmp_path/'dataset').exists()
