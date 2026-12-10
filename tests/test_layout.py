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



@pytest.mark.parametrize('mode',['fresh','reuse','import'])
def test_benchmark_audits_published_lock_for_every_execution_path(tmp_path,mode):
    """Exercise the actual stage publication and final audit without full SAR ETL.

    benchmark.py is a batch module, not importable independently of its eight
    ETL checkpoints. Execute these two top-level blocks in a small namespace
    to reproduce the fresh-solver NameError and check all lock paths.
    """
    import ast
    from types import SimpleNamespace
    import pandas as pd
    from opensarship.pipeline import sha256_file

    stage=Path(__file__).resolve().parents[1]/'src/opensarship/stages/benchmark.py'
    tree=ast.parse(stage.read_text(encoding='utf-8'))
    publish=next(n for n in tree.body if isinstance(n,ast.If)
                 and ast.unparse(n.test)=='not reused or imported')
    audit=next(n for n in tree.body if isinstance(n,ast.Expr)
               and isinstance(n.value,ast.Call)
               and isinstance(n.value.func,ast.Name) and n.value.func.id=='check'
               and n.value.args and isinstance(n.value.args[0],ast.Constant)
               and n.value.args[0].value=='lock_exact_test_ids')
    lock_path=tmp_path/'static_split_lock.json'
    import_path=tmp_path/'import_split_lock.json'
    payload={'revision':'3_static_train_test_score10','parents':{},
             'config':{'test_observations':2},'class_allowlist':{}}
    signature=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    old_bytes=None
    checks=[]
    ns=dict(lock_path=lock_path,import_path=import_path,lock_payload=payload,
            lock_signature=signature,reused=mode!='fresh',imported=mode=='import',
            test_ids={'a','b'},solver_status=0,solver_message='optimal',solver_gap=0.,
            scipy=SimpleNamespace(__version__='test'),json=json,sha256_file=sha256_file,
            read_split_lock=read_split_lock,
            D=pd.DataFrame({'observation_id':['a','b','c'],'split':['test','test','train']}),
            check=lambda name,actual,expected:checks.append((name,actual,expected)))
    if mode!='fresh':
        prior=lock_path if mode=='reuse' else import_path
        write_lock(prior,['a','b'])
        ns['lock']=read_split_lock(prior)
        old_bytes=prior.read_bytes()
    # Fresh solve must not depend on an in-memory variable called lock.
    for block in (publish,audit):
        exec(compile(ast.Module(body=[block],type_ignores=[]),str(stage),'exec'),ns)
    assert checks==[('lock_exact_test_ids',0,0)]
    assert read_split_lock(lock_path)['test_observation_ids']==['a','b']
    if mode=='reuse':
        assert lock_path.read_bytes()==old_bytes
    elif mode=='import':
        assert import_path.read_bytes()==old_bytes
        assert read_split_lock(lock_path)['imported_lock_sha256']==sha256_file(import_path)
    # Change the persisted IDs, while leaving the in-memory assignment intact.
    # The readiness check must compare the real file, not an in-memory copy.
    tampered=read_split_lock(lock_path)
    tampered['test_observation_ids']=['a','c']
    lock_path.write_text(json.dumps(tampered),encoding='utf-8')
    exec(compile(ast.Module(body=[audit],type_ignores=[]),str(stage),'exec'),ns)
    assert checks[-1]==('lock_exact_test_ids',2,0)


def test_historical_vqa_relocation(tmp_path):
    from opensarship.layout import migrate_historical_products
    from opensarship.split_exports import digest,write_json,verify_manifest
    from opensarship.pipeline import sha256_file
    identity={"test":"historical"}
    old=tmp_path/"enhancements/tasks/vqa/v0.6.0"/digest(identity)
    old.mkdir(parents=True);(old/"train.parquet").write_bytes(b"fixture")
    schema="opensarship-vqa-parquet-v3"
    write_json(old/"manifest.json",{"schema":schema,"identity":identity,"identity_sha256":old.name,
        "files":{"train.parquet":sha256_file(old/"train.parquet")}})
    manifest=(old/"manifest.json").read_bytes()
    migrate_historical_products(tmp_path)
    dest=tmp_path/"outputs/vqa/v0.6.0"/old.name
    assert not old.exists() and (dest/"manifest.json").read_bytes()==manifest
    verify_manifest(dest,schema)
    migrate_historical_products(tmp_path)


def test_migration_empty_workspace_and_legacy_receipts(tmp_path):
    from opensarship.layout import migrate_historical_products
    migrate_historical_products(tmp_path)
    legacy=tmp_path/"outputs/prepared/run-old"
    legacy.mkdir(parents=True)
    (legacy/"receipt.json").write_bytes(b"absolute original path")
    pointer=tmp_path/"outputs/latest_prepared.json"
    pointer.write_bytes(b"original pointer")
    migrate_historical_products(tmp_path)
    runs=list((tmp_path/"archived/legacy_preparation").iterdir())
    assert len(runs)==1
    assert (runs[0]/"prepared/run-old/receipt.json").read_bytes()==b"absolute original path"
    assert (runs[0]/"latest_prepared.json").read_bytes()==b"original pointer"
    assert not legacy.exists() and not pointer.exists()
    migrate_historical_products(tmp_path)
    assert len(list((tmp_path/"archived/legacy_preparation").iterdir()))==1
