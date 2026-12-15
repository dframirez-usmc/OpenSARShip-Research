import json
from pathlib import Path
import pandas as pd
import pytest
from opensarship import preparation as prep
from opensarship.width_migration import (LEGACY_TAG, WIDTH_TAG, LEGACY_FIELD, WIDTH_FIELD,
    identity, migrate_xml_bytes, derive_width_manifest, apply_width_migration, UnverifiedXML)
from opensarship.reference_capture import digest_rows
from test_preparation import fixture_pipeline, materialize


def xml_value(value='27.250000'):
    return ('<?xml version="1.0" encoding="UTF-8"?>\r\n<ShipList><ship><AISShipInformation>'
            '<Width>27</Width></AISShipInformation><MarineTrafficInformation>'
            f'<{LEGACY_TAG}>{value}</{LEGACY_TAG}>'
            '</MarineTrafficInformation></ship></ShipList>\r\n').encode()


def test_exact_xml_tag_change_and_idempotency():
    raw=xml_value()
    new,n=migrate_xml_bytes(raw,identity(raw))
    assert n==1 and new==raw.replace(LEGACY_TAG.encode(),WIDTH_TAG.encode())
    assert migrate_xml_bytes(new,identity(raw))==(new,1)
    assert b'<Width>27</Width>' in new and b'27.250000' in new
    with pytest.raises(UnverifiedXML):
        migrate_xml_bytes(new.replace(b'27.250000',b'28.250000'),identity(raw))
    with pytest.raises(UnverifiedXML):
        migrate_xml_bytes(new+b'\n',identity(raw))


def test_non_target_or_ambiguous_xml_rejected():
    raw=xml_value().replace(b'MarineTrafficInformation',b'AnotherSection')
    with pytest.raises(ValueError,match='structure'):migrate_xml_bytes(raw,identity(raw))
    raw=xml_value().replace(b'</ShipList>',f'<!-- <{LEGACY_TAG}>x</{LEGACY_TAG}> --></ShipList>'.encode())
    with pytest.raises(ValueError,match='context'):migrate_xml_bytes(raw,identity(raw))
    raw=xml_value().replace(b'</MarineTrafficInformation>',f'<{WIDTH_TAG}>27</{WIDTH_TAG}></MarineTrafficInformation>'.encode())
    with pytest.raises(ValueError,match='pre-existing'):migrate_xml_bytes(raw,identity(raw))


def test_unrelated_xml_is_byte_identical():
    raw=b'<Metadata><Width>31</Width></Metadata>'
    assert migrate_xml_bytes(raw,identity(raw))==(raw,0)


def fixture_width(monkeypatch,root):
    m,pairs,calls=fixture_pipeline(monkeypatch,root)
    rows=[];before=dict(m.before);after=dict(m.after);changed=[];new_pairs=[]
    for a,b,raw,k in pairs:
        if k=='xml':
            raw=xml_value();before[a]=identity(raw);after[b]=identity(raw);changed.append(b)
        new_pairs.append((a,b,raw,k))
        rows.append(dict(original=a,destination=b,size_bytes=str(len(raw)),sha256=identity(raw)[1],file_kind=k))
    legacy=prep.PreparationManifest(tuple(rows),m.metadata,before,after)
    monkeypatch.setattr(prep,'load_preparation_manifest',lambda root:legacy)
    def extract(root,stage,report,records,sevenzip=None):
        materialize(stage,new_pairs);report.mkdir()
    monkeypatch.setattr(prep,'extract_verified',extract)
    def audit(cfg,initial,dirs):
        d,current,pending=prep.inspect_width_dataset(cfg.data_root,legacy)
        assert d['canonical_complete'] and not pending
        calls.append(cfg.data_root)
        return pd.DataFrame(),{}
    monkeypatch.setattr(prep,'make_audit',audit)
    return legacy,new_pairs,changed,calls


@pytest.mark.parametrize('state',['old','mixed','current','absent'])
def test_migration_setup_states(tmp_path,monkeypatch,state):
    legacy,pairs,changed,calls=fixture_width(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'
    if state!='absent':
        materialize(ds,pairs,True)
        current,pending=derive_width_manifest(ds,legacy)
        if state=='mixed':apply_width_migration(ds,legacy,current,pending[:1])
        if state=='current':apply_width_migration(ds,legacy,current,pending)
        monkeypatch.setattr(prep,'extract_verified',lambda *a,**k:pytest.fail('Complete anchored dataset must not be re-extracted'))
    cfg=prep.prepare_dataset(tmp_path,offline=True)
    for rel in changed:
        assert f'<{WIDTH_TAG}>' .encode() in (ds/rel).read_bytes()
    assert prep.audit_dataset(tmp_path)['exact_matches']
    backups=list((tmp_path/'archived/recovered_datasets').glob('run-*/dataset'))
    assert len(backups)==int(state in ('old','mixed'))
    if backups:assert any(LEGACY_TAG.encode() in (backups[0]/r).read_bytes() for r in changed)
    assert len(calls)==1 and not (tmp_path/'prepare_work').exists()
    receipt=json.loads((tmp_path/'enhancements/outputs/latest_prepared.json').read_text())
    monkeypatch.setattr(prep,'latest_prepared',lambda root:(cfg,pd.DataFrame(),receipt))
    prep.prepare_dataset(tmp_path,offline=True)
    assert len(calls)==1 and len(list((tmp_path/'archived/recovered_datasets').glob('run-*/dataset')))==len(backups)


def test_xml_migration_rolls_back_after_failed_scientific_validation(tmp_path,monkeypatch):
    legacy,pairs,changed,calls=fixture_width(monkeypatch,tmp_path)
    ds=tmp_path/'dataset';materialize(ds,pairs,True)
    monkeypatch.setattr(prep,'validate_scientific_audit',lambda *a,**k:(_ for _ in ()).throw(ValueError('scientific mismatch')))
    with pytest.raises(ValueError,match='scientific mismatch'):prep.prepare_dataset(tmp_path,offline=True)
    assert all(identity((ds/r).read_bytes())==legacy.after[r] for r in changed)
    assert not (tmp_path/'enhancements/outputs/latest_prepared.json').exists()
    assert not (tmp_path/'prepare_work').exists()


def test_tampered_migrated_xml_is_not_accepted(tmp_path,monkeypatch):
    legacy,pairs,changed,calls=fixture_width(monkeypatch,tmp_path)
    ds=tmp_path/'dataset';materialize(ds,pairs,True)
    current,pending=derive_width_manifest(ds,legacy);apply_width_migration(ds,legacy,current,pending)
    path=ds/changed[0];path.write_bytes(path.read_bytes().replace(b'27.250000',b'29.250000'))
    d,cur,pending=prep.inspect_width_dataset(ds,legacy)
    assert not d['canonical_complete'] and cur is None


def test_digest_header_change_is_not_value_change():
    frame=pd.DataFrame({'id':['a','b'],LEGACY_FIELD:['27.25','']})
    anchor=digest_rows(frame,['id',LEGACY_FIELD],['id'])
    new=frame.rename(columns={LEGACY_FIELD:WIDTH_FIELD})
    assert digest_rows(new,['id',WIDTH_FIELD],['id'])['sha256']!=anchor['sha256']
    assert digest_rows(new.rename(columns={WIDTH_FIELD:LEGACY_FIELD}),['id',LEGACY_FIELD],['id'])==anchor
    new.loc[0,WIDTH_FIELD]='30'
    assert digest_rows(new.rename(columns={WIDTH_FIELD:LEGACY_FIELD}),['id',LEGACY_FIELD],['id'])!=anchor


@pytest.fixture
def scientific_reference_fixture(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from copy import deepcopy
    from opensarship.reference_capture import SCHEMA
    a=pd.DataFrame([dict(dataset='OpenSARShip-1',original_relative_path='image.tif',
                         proposed_relative_path='image.tif',status='unchanged',file_kind='image',
                         **{WIDTH_FIELD:'27.25'})])
    key=['dataset','original_relative_path'];old_columns=key+[LEGACY_FIELD];new_columns=key+[WIDTH_FIELD]
    old={'schema':SCHEMA,'reference_profile':'standardized_consolidated','counts':{'repaired_callsign_placeholders':14},
         'file_inventory':{'sha256':'historical'},
         'image_associations':digest_rows(a.rename(columns={WIDTH_FIELD:LEGACY_FIELD}),old_columns,key),
         'observation_groups':{'sha256':'groups'},'research_eligibility':{'sha256':'eligibility'}}
    path=tmp_path/prep.LEGACY_REFERENCE;path.parent.mkdir(parents=True);path.write_text(json.dumps(old))
    new={**deepcopy(old),'file_inventory':{'sha256':'current'},
         'image_associations':digest_rows(a,new_columns,key)}
    manifest=SimpleNamespace(metadata={'expected_file_inventory':new['file_inventory'],
        'expected_stable_image_links':digest_rows(a,key,key),'width_migration':{'fields_renamed':1}})
    counts={'placeholders':14}
    monkeypatch.setattr(prep,'load_tables',lambda cfg,phase,tables:({'df_ships':pd.DataFrame({'flag_callsign_repaired_placeholder':[True]*counts['placeholders']})} if phase==4 else {t:None for t in tables}))
    def snapshot(audit,*args,**kwargs):
        assert kwargs['strict_counts'] is False
        return {**deepcopy(new),'image_associations':digest_rows(audit,new_columns,key)}
    monkeypatch.setattr(prep,'snapshot_manifest',snapshot)
    dest=tmp_path/prep.REFERENCE
    pinned={**deepcopy(new),'width_migration':manifest.metadata['width_migration']}
    dest.write_text(json.dumps(pinned))
    return a,manifest,dest,counts


def test_current_reference_agreement_preserves_reference(tmp_path,scientific_reference_fixture):
    a,manifest,dest,_=scientific_reference_fixture
    saved=dest.read_bytes()
    result=prep.validate_scientific_audit(None,a,manifest,tmp_path)
    assert result['historical_scientific_equivalence']=='PASSED'
    assert result['approved_reference_status']=='PASSED'
    assert result['canonical_source_verified'] and result['developmental_accounting_verified']
    assert result['reference_differences']==[] and result['count_deltas']=={}
    assert dest.read_bytes()==saved


def test_developmental_reference_deviation_is_review(tmp_path,scientific_reference_fixture):
    a,manifest,dest,counts=scientific_reference_fixture
    saved=dest.read_bytes()
    altered=a.copy();altered[WIDTH_FIELD]='28'
    counts['placeholders']=13
    result=prep.validate_scientific_audit(None,altered,manifest,tmp_path)
    assert result['historical_scientific_equivalence']=='REVIEW'
    assert result['approved_reference_status']=='REVIEW'
    assert result['canonical_source_verified'] and result['developmental_accounting_verified']
    assert set(result['reference_differences'])=={'counts','image_associations'}
    assert set(result['historical_reference_differences'])=={'counts','image_associations'}
    assert result['count_deltas']=={'repaired_callsign_placeholders':{'reference':14,'observed':13}}
    assert dest.read_bytes()==saved


def test_missing_reference_is_not_created(tmp_path,scientific_reference_fixture):
    a,manifest,dest,_=scientific_reference_fixture
    dest.unlink()
    with pytest.raises(FileNotFoundError):
        prep.validate_scientific_audit(None,a,manifest,tmp_path)
    assert not dest.exists()


@pytest.mark.parametrize('field',['file_inventory','width_migration'])
def test_canonical_reference_fingerprint_mismatch_is_fatal(tmp_path,scientific_reference_fixture,field):
    a,manifest,dest,_=scientific_reference_fixture
    corrupt=json.loads(dest.read_text())
    corrupt[field]={'invalid':True}
    dest.write_text(json.dumps(corrupt))
    saved=dest.read_bytes()
    with pytest.raises(ValueError,match='Current canonical source fingerprint mismatch'):
        prep.validate_scientific_audit(None,a,manifest,tmp_path)
    assert dest.read_bytes()==saved


def test_scientific_inventory_mismatch_is_fatal(tmp_path,scientific_reference_fixture):
    a,manifest,dest,_=scientific_reference_fixture
    saved=dest.read_bytes()
    manifest.metadata['expected_file_inventory']={'sha256':'different'}
    with pytest.raises(ValueError,match='Final scientific inventory differs'):
        prep.validate_scientific_audit(None,a,manifest,tmp_path)
    assert dest.read_bytes()==saved
