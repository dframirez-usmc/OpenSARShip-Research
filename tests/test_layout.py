import hashlib
import json
from pathlib import Path
import pytest
from opensarship.layout import migrate_legacy_layout, read_split_lock, stage_prior_split
from opensarship import preparation as prep


def test_move_known_legacy_products(tmp_path):
    (tmp_path/'enhancements').mkdir()
    (tmp_path/'archived').mkdir()
    for rel in ['labels/metadata/product.json','labels/recovered_datasets/run/dataset/old.xml','labels/notes.txt']:
        p=tmp_path/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(rel)
    migrate_legacy_layout(tmp_path)
    assert (tmp_path/'enhancements/metadata/product.json').read_text()=='labels/metadata/product.json'
    assert (tmp_path/'archived/recovered_datasets/run/dataset/old.xml').is_file()
    assert (tmp_path/'labels/notes.txt').is_file()
    migrate_legacy_layout(tmp_path)


def test_layout_collision_fails_before_move(tmp_path):
    for rel in ['labels/metadata','enhancements/metadata','archived','labels/recovered_datasets']:
        (tmp_path/rel).mkdir(parents=True)
    with pytest.raises(FileExistsError): migrate_legacy_layout(tmp_path)
    assert (tmp_path/'labels/recovered_datasets').is_dir()


def write_lock(path,ids):
    p={'revision':'3_static_train_test_score10','parents':{},'config':{'test_observations':len(ids)},'class_allowlist':{}}
    p['signature']=hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest()
    p['test_observation_ids']=ids
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(p))
    return path


def test_frozen_split_migration(tmp_path):
    old=write_lock(tmp_path/'outputs/prepared/run-a/benchmark/static_split_lock.json',['a','b'])
    new=tmp_path/'enhancements/outputs/prepared/run-b'
    stage_prior_split(tmp_path,new)
    staged=new/'benchmark/import_split_lock.json'
    assert staged.read_bytes()==old.read_bytes()
    assert read_split_lock(staged)['test_observation_ids']==['a','b']
    stage_prior_split(tmp_path,new)
    assert staged.read_bytes()==old.read_bytes()


def test_ambiguous_locks_refused(tmp_path):
    a=write_lock(tmp_path/'outputs/prepared/run-a/benchmark/static_split_lock.json',['a'])
    write_lock(tmp_path/'outputs/prepared/run-b/benchmark/static_split_lock.json',['b'])
    new=tmp_path/'enhancements/outputs/prepared/run-c'
    with pytest.raises(ValueError,match='Multiple historical'): stage_prior_split(tmp_path,new)
    stage_prior_split(tmp_path,new,import_lock=a)
    assert read_split_lock(new/'benchmark/import_split_lock.json')['test_observation_ids']==['a']


def test_read_only_gate_does_not_prepare(tmp_path,monkeypatch):
    monkeypatch.setattr(prep,'prepare_dataset',lambda *a,**k:pytest.fail('Unexpected source preparation'))
    with pytest.raises(FileNotFoundError,match='Approved canonical reference'):
        prep.require_finalized_dataset(tmp_path)
    assert list(tmp_path.iterdir())==[]
