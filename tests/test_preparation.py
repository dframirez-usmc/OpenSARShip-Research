import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
import pytest
from opensarship import preparation as prep
from opensarship import acquisition as acq


def identity(raw): return (len(raw), hashlib.sha256(raw).hexdigest())


def tiny_manifest():
    pairs=[('OpenSARShip_1/Patch_RGB/a_vv.png','OpenSARShip_1/Patch_RGB/a_VV.png',b'png','image'),
           ('OpenSARShip_1/scene/ReadMe.pdf','OpenSARShip_1/ReadMe.pdf',b'doc','documentation'),
           ('OpenSARShip_1/scene2/ReadMe.pdf','',b'doc','documentation'),
           ('OpenSARShip_2/Ship.xml','OpenSARShip_2/Ship.xml',b'<ShipList/>','xml'),
           ('OpenSARShip_uint8/Cargo/1_2_3_4_y2.jpg','OpenSARShip_uint8/Cargo/1_2_3_4_VV.jpg',b'jpeg','image')]
    rows=tuple(dict(original=a,destination=b,size_bytes=str(len(raw)),sha256=identity(raw)[1],file_kind=k) for a,b,raw,k in pairs)
    return prep.PreparationManifest(rows,{}, {a:identity(raw) for a,b,raw,k in pairs},{b:identity(raw) for a,b,raw,k in pairs if b}), pairs


def materialize(root,pairs,canonical=False):
    root.mkdir(parents=True,exist_ok=True)
    # README consolidation keeps its original scene folders, just as the real
    # corpus has image/XML files in every scene. Empty dirs aren't in manifest.
    for a,b,raw,k in pairs:
        key=b if canonical else a
        if not key: continue
        p=root/key; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw)


def test_real_pinned_preparation_manifest():
    root=Path(__file__).resolve().parents[1]
    m=prep.load_preparation_manifest(root)
    assert len(m.before)==119700 and len(m.after)==119660
    assert sum(r['original']!=r['destination'] and r['file_kind']!='documentation' for r in m.rows)==92677
    assert sum(not r['destination'] for r in m.rows)==40
    jpegs=[r for r in m.rows if r['original'].startswith('OpenSARShip_uint8/')]
    assert len(jpegs)==26679
    assert all(Path(r['original']).stem.split('_')[:4]==Path(r['destination']).stem.split('_')[:4] for r in jpegs)
    assert sum(Path(r['original']).stem.split('_')[-1].startswith('y') for r in jpegs)==585


def test_exact_scan_detects_missing_extra_and_modified(tmp_path):
    expected={'a/x':identity(b'x'),'a/y':identity(b'y')}
    (tmp_path/'a').mkdir(); (tmp_path/'a/x').write_bytes(b'z'); (tmp_path/'a/Z').write_bytes(b'y')
    result=prep.scan_dataset(tmp_path,expected)
    assert result['changed']==['a/x'] and result['missing']==['a/y'] and result['unexpected']==['a/Z'] and not result['matches']
    (tmp_path/'a/x').write_bytes(b'x'); (tmp_path/'a/Z').rename(tmp_path/'a/y')
    assert prep.scan_dataset(tmp_path,expected)['matches']


def test_pinned_archive_verification_and_replacement(tmp_path,monkeypatch):
    downloads=tmp_path/'downloads'; downloads.mkdir()
    import io
    sources={}
    for name in prep.REQUIRED_ARCHIVES:
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z: z.writestr('a',name)
        sources[name]=b.getvalue()
        monkeypatch.setitem(acq.REFERENCE,name,{'sha256':identity(sources[name])[1]})
    (downloads/prep.REQUIRED_ARCHIVES[0]).write_bytes(sources[prep.REQUIRED_ARCHIVES[0]])
    (downloads/prep.REQUIRED_ARCHIVES[1]).write_bytes(b'bad zip')
    calls=[]
    monkeypatch.setattr(acq,'confirm_download',lambda names,assume_yes: calls.append(names) or True)
    def get(name,folder,*,expected_sha256):
        assert expected_sha256==identity(sources[name])[1]; p=folder/name; p.write_bytes(sources[name]); return p
    monkeypatch.setattr(acq,'download',get)
    with pytest.raises(ValueError,match='Missing or invalid'): prep.verify_archives(tmp_path,offline=True)
    assert (downloads/prep.REQUIRED_ARCHIVES[1]).read_bytes()==b'bad zip'
    assert len(prep.verify_archives(tmp_path))==3 and calls==[list(prep.REQUIRED_ARCHIVES[1:])]
    assert len(list(downloads.glob('invalid-archives-*')))==1
    assert len((downloads/'download_checksums.sha256').read_text().splitlines())==3
    calls.clear(); prep.verify_archives(tmp_path,offline=True); assert not calls


def test_download_decline_keeps_invalid_archive(tmp_path,monkeypatch):
    downloads=tmp_path/'downloads'; downloads.mkdir(); p=downloads/prep.REQUIRED_ARCHIVES[0]; p.write_bytes(b'bad')
    monkeypatch.setattr(acq,'confirm_download',lambda *a,**k:False)
    monkeypatch.setattr(acq,'download',lambda *a,**k:pytest.fail('Network not authorized'))
    with pytest.raises(RuntimeError,match='cancelled'): prep.verify_archives(tmp_path)
    assert p.read_bytes()==b'bad'


def fixture_pipeline(monkeypatch, root):
    m,pairs=tiny_manifest()
    # Add genuine files under scene dirs so they are not empty after consolidation.
    for name in ('scene','scene2'):
        rel=f'OpenSARShip_1/{name}/Ship.xml'; raw=b'<ShipList/>'
        row=dict(original=rel,destination=rel,size_bytes=str(len(raw)),sha256=identity(raw)[1],file_kind='xml')
        m=prep.PreparationManifest(m.rows+(row,),m.metadata,{**m.before,rel:identity(raw)},{**m.after,rel:identity(raw)})
        pairs.append((rel,rel,raw,'xml'))
    monkeypatch.setattr(prep,'load_preparation_manifest',lambda root:m)
    monkeypatch.setattr(prep,'verify_archives',lambda *a,**k:[])
    def extract(root,stage,report,records,sevenzip=None):
        materialize(stage,pairs); report.mkdir()
    monkeypatch.setattr(prep,'extract_verified',extract)
    monkeypatch.setattr(prep,'repair_dataset',lambda *a,**k:0)
    # Expensive scientific stages are stubbed; real file scan, rename engine,
    # reports and publication/rollback are exercised.
    monkeypatch.setattr(prep,'snapshot',lambda *a,**k:({},set()))
    calls=[]
    def audit(cfg,initial,dirs):
        assert prep.scan_dataset(cfg.data_root,m.after)['matches']; calls.append(cfg.data_root); return pd.DataFrame(),{}
    monkeypatch.setattr(prep,'make_audit',audit)
    monkeypatch.setattr(prep,'save_reports',lambda *a,**k:None)
    monkeypatch.setattr(prep,'read_audit',lambda *a,**k:(pd.DataFrame(),{},'hash'))
    monkeypatch.setattr(prep,'validate_scientific_audit',lambda *a,**k:{'passed':True})
    return m,pairs,calls


@pytest.mark.parametrize('state',['absent','incomplete','canonical'])
def test_unified_preparation_states(tmp_path,monkeypatch,state,capsys):
    m,pairs,calls=fixture_pipeline(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'
    if state=='incomplete':
        ds.mkdir(); (ds/'unrecognized_file').write_bytes(b'old')
    elif state=='canonical': materialize(ds,pairs,True)
    cfg=prep.prepare_dataset(tmp_path)
    assert calls==[ds] and cfg.data_root==ds and prep.scan_dataset(ds,m.after)['matches']
    assert not (tmp_path/'prepare_work').exists()
    receipt=json.loads((tmp_path/'enhancements/outputs/latest_prepared.json').read_text())
    assert receipt['complete'] and receipt['manifest_sha256']==prep.MANIFEST_SHA256
    # Reuse without rerunning ETL after exact dataset verification.
    monkeypatch.setattr(prep,'latest_prepared',lambda root:(cfg,pd.DataFrame(),receipt))
    capsys.readouterr()
    assert prep.prepare_dataset(tmp_path)==cfg and calls==[ds]
    text=capsys.readouterr().out
    assert all(f'Step {i} of 4:' in text for i in range(1,5))


def test_rebuild_rolls_back_on_failed_final_validation(tmp_path,monkeypatch):
    m,pairs,calls=fixture_pipeline(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'; ds.mkdir(); (ds/'old.txt').write_bytes(b'keep')
    def fail(*a,**k): raise ValueError('injected scientific failure')
    monkeypatch.setattr(prep,'validate_scientific_audit',fail)
    with pytest.raises(ValueError,match='injected'): prep.prepare_dataset(tmp_path)
    assert {p.name:p.read_bytes() for p in ds.iterdir()}=={'old.txt':b'keep'}
    assert not (tmp_path/'enhancements/outputs/latest_prepared.json').exists() and not (tmp_path/'prepare_work').exists()


def test_no_dataset_published_on_failed_validation(tmp_path,monkeypatch):
    fixture_pipeline(monkeypatch,tmp_path)
    monkeypatch.setattr(prep,'validate_scientific_audit',lambda *a,**k: (_ for _ in ()).throw(ValueError('fail')))
    with pytest.raises(ValueError,match='fail'): prep.prepare_dataset(tmp_path)
    assert not (tmp_path/'dataset').exists()


def test_split_uses_shared_api(tmp_path,monkeypatch):
    from opensarship.pipeline import RunConfig
    from opensarship import split_exports, layout
    cfg=RunConfig(tmp_path/'dataset',tmp_path/'output',code_root=tmp_path)
    monkeypatch.setattr(prep,'require_finalized_dataset',lambda root:cfg)
    monkeypatch.setattr(prep,'stage_prior_split',lambda *a,**k:None)
    monkeypatch.setattr(layout,'read_split_lock',lambda path:{'config':{'test_observations':1212}})
    monkeypatch.setattr(split_exports,'validate_split',lambda *a:None)
    def build(config,**kw):
        assert config==cfg and kw['seed']==42 and kw['test_observations']==1212
        assert kw['solver_time_limit_sec']==100.
        return {'benchmark':True}
    monkeypatch.setattr(prep,'build_benchmark',build)
    with pytest.raises(ValueError,match='No frozen historical split'):
        prep.split_dataset(tmp_path,export=False)
    with pytest.raises(ValueError,match='Fresh legacy optimization is retired'):
        prep.split_dataset(tmp_path,allow_new_split=True,export=False)


def test_committed_reference_matches_pinned_manifest():
    root=Path(__file__).resolve().parents[1]
    m=prep.load_preparation_manifest(root)
    reference=json.loads((root/prep.LEGACY_REFERENCE).read_text())
    assert m.metadata['expected_file_inventory']==reference['file_inventory']
    assert reference['counts']['eligible_images']==119479
    assert reference['counts']['eligible_observations']==15697


def test_extra_files_do_not_mask_missing_or_corrupt_expected(tmp_path):
    expected={'a/x':identity(b'x'),'a/y':identity(b'y')}
    (tmp_path/'a').mkdir(); (tmp_path/'a/x').write_bytes(b'x')
    (tmp_path/'a/extra.json').write_bytes(b'y')
    r=prep.scan_dataset(tmp_path,expected,allow_extras=True)
    assert r['observed_files']==r['expected_files']==2
    assert r['missing']==['a/y'] and not r['matches']
    (tmp_path/'a/y').write_bytes(b'z')  # same byte count, wrong SHA
    r=prep.scan_dataset(tmp_path,expected,allow_extras=True)
    assert r['changed']==['a/y'] and not r['matches']
    (tmp_path/'a/y').write_bytes(b'y'); (tmp_path/'empty').mkdir()
    r=prep.scan_dataset(tmp_path,expected,allow_extras=True)
    assert r['matches'] and r['canonical_complete'] and not r['exact_matches']
    assert r['unexpected']==['a/extra.json'] and r['unexpected_directories']==['empty']
    assert r['verified_expected_files']==2
    assert not prep.scan_dataset(tmp_path,expected)['matches']


def test_setup_refuses_extras_without_modifying_source(tmp_path,monkeypatch):
    m,pairs,calls=fixture_pipeline(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'; materialize(ds,pairs,True)
    # Extra root, nested, XML and same-extension image, including malformed XML.
    extras={'notes.json':b'{}','OpenSARShip_1/Patch_RGB/bonus.png':b'not png',
            'OpenSARShip_2/extra.xml':b'not xml','OpenSARShip_1/new_folder/a.jpg':b'extra'}
    for rel,raw in extras.items():
        p=ds/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw)
    # Complete legacy alias roots must not displace the canonical roots.
    for name in ('OpenSARShip-1','OpenSARShip-2','OpenSARShip-uint8'): (ds/name).mkdir()
    from opensarship.standardization import snapshot
    monkeypatch.setattr(prep,'snapshot',snapshot)
    def audit(cfg,initial,dirs):
        assert cfg.canonical_inventory
        assert {cfg.dataset_paths[d].name+'/'+r for d,r in initial}==set(m.after)
        assert ('OpenSARShip-1','new_folder') not in dirs
        calls.append(cfg.data_root); return pd.DataFrame(),{}
    monkeypatch.setattr(prep,'make_audit',audit)
    monkeypatch.setattr(prep,'extract_verified',lambda *a,**k:pytest.fail('Do not rebuild complete canonical data'))
    with pytest.raises(ValueError,match='Golden dataset contains extra'):
        prep.prepare_dataset(tmp_path)
    assert calls==[] and all((ds/r).read_bytes()==b for r,b in extras.items())
    assert (tmp_path/'enhancements').is_dir()


def test_rebuild_preserves_entire_original_tree_in_labels(tmp_path,monkeypatch):
    m,pairs,calls=fixture_pipeline(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'; materialize(ds,pairs,True)
    changed=next(iter(m.after)); (ds/changed).write_bytes(b'custom modification')
    (ds/'custom').mkdir(); (ds/'custom/annotation.json').write_text('{"label":"custom"}')
    (ds/'custom/empty').mkdir()
    original={p.relative_to(ds).as_posix():p.read_bytes() for p in ds.rglob('*') if p.is_file()}
    prep.prepare_dataset(tmp_path)
    backup,=list((tmp_path/'archived/recovered_datasets').glob('run-*/dataset'))
    assert {p.relative_to(backup).as_posix():p.read_bytes() for p in backup.rglob('*') if p.is_file()}==original
    assert (backup/'custom/empty').is_dir()
    assert prep.scan_dataset(ds,m.after)['matches']
    assert (backup.parent/'preservation.json').is_file()
    assert not (tmp_path/'prepare_work').exists()


def test_unsafe_extra_symlink_is_not_followed(tmp_path):
    (tmp_path/'x').write_bytes(b'x')
    try: (tmp_path/'unsafe').symlink_to(tmp_path/'x')
    except (OSError,NotImplementedError): pytest.skip('Symlink unavailable')
    with pytest.raises(ValueError,match='Symbolic link or reparse point'):
        prep.scan_dataset(tmp_path,{'x':identity(b'x')},allow_extras=True)
    assert (tmp_path/'unsafe').is_symlink()


def test_read_only_audit_dataset(tmp_path,monkeypatch):
    m,pairs=tiny_manifest()
    monkeypatch.setattr(prep,'load_preparation_manifest',lambda root:m)
    materialize(tmp_path/'dataset',pairs,True)
    (tmp_path/'dataset/notes.json').write_text('{}')
    r=prep.audit_dataset(tmp_path)
    assert r['canonical_complete'] and r['unexpected']==['notes.json']
    assert not (tmp_path/'reports').exists() and not (tmp_path/'downloads').exists()



def canonical_only_fixture(tmp_path, monkeypatch):
    m,pairs,calls=fixture_pipeline(monkeypatch,tmp_path)
    ds=tmp_path/'dataset'; materialize(ds,pairs,True)
    current=prep.PreparationManifest(m.rows,{'width_migration':{}},m.before,m.after)
    def inspect(dataset, legacy):
        diff=prep.scan_dataset(dataset,m.after)
        return diff,current,[]
    monkeypatch.setattr(prep,'inspect_width_dataset',inspect)
    ref=tmp_path/prep.REFERENCE; ref.parent.mkdir(parents=True); ref.write_text('{}')
    for name in ('verify_archives','extract_verified','apply_width_migration','migrate_legacy_layout','migrate_historical_products'):
        monkeypatch.setattr(prep,name,lambda *a,**k:pytest.fail('Forbidden in canonical-only mode'))
    pointer=tmp_path/'enhancements/outputs/latest_prepared.json'
    pointer.parent.mkdir(parents=True)
    old=pointer.parent/'prepared/run-stale'; old.mkdir(parents=True)
    report=tmp_path/'reports/preparation/run-stale/final_audit'; report.mkdir(parents=True)
    pointer.write_text(json.dumps({'complete':True,'manifest_sha256':prep.MANIFEST_SHA256,'width_schema':prep.WIDTH_SCHEMA,
                                   'output_root':old.relative_to(tmp_path).as_posix(),'audit_root':report.relative_to(tmp_path).as_posix(),'audit_sha256':'old'}))
    return m,ds,calls,pointer,old


def test_canonical_only_rebuilds_missing_inventory(tmp_path,monkeypatch):
    m,ds,calls,pointer,old=canonical_only_fixture(tmp_path,monkeypatch)
    with pytest.raises(FileNotFoundError): prep.latest_prepared(tmp_path)
    cfg=prep.prepare_dataset(tmp_path,canonical_only=True)
    assert cfg.output_root!=old and old.is_dir() and calls==[ds]
    assert json.loads(pointer.read_text())['output_root']==cfg.output_root.relative_to(tmp_path).as_posix()
    assert prep.scan_dataset(ds,m.after)['exact_matches']
    assert not (tmp_path/'downloads').exists()


@pytest.mark.parametrize('defect',['missing','modified','extra'])
def test_canonical_only_refuses_source_defects(tmp_path,monkeypatch,defect):
    m,ds,calls,pointer,old=canonical_only_fixture(tmp_path,monkeypatch)
    p=ds/next(iter(m.after))
    if defect=='missing': p.unlink()
    elif defect=='modified': p.write_bytes(b'changed')
    else: (ds/'extra.txt').write_bytes(b'extra')
    before=pointer.read_bytes()
    with pytest.raises(ValueError,match='Canonical-only setup requires the exact'):
        prep.prepare_dataset(tmp_path,canonical_only=True)
    assert pointer.read_bytes()==before and not calls
    assert not (tmp_path/'downloads').exists()


def test_canonical_only_failed_etl_preserves_pointer(tmp_path,monkeypatch):
    m,ds,calls,pointer,old=canonical_only_fixture(tmp_path,monkeypatch)
    before=pointer.read_bytes()
    def fail(*a,**k): raise ValueError('injected scientific failure')
    monkeypatch.setattr(prep,'validate_scientific_audit',fail)
    with pytest.raises(ValueError,match='injected scientific failure'):
        prep.prepare_dataset(tmp_path,canonical_only=True)
    assert pointer.read_bytes()==before and prep.scan_dataset(ds,m.after)['exact_matches']
    assert not (tmp_path/'prepare_work').exists()
