"""Conservative local workspace migration and exact frozen-split preservation."""
from pathlib import Path
import hashlib
import json
import shutil
from . import acquisition as acq


def migrate_legacy_layout(root):
    """Move known legacy directories without merging/overwriting anything.

    Called only from the setup transaction. Unrecognized files and old ETL
    remain in place for explicit archival; checkpoint paths are not relocatable.
    """
    root=Path(root).resolve()
    old=root/'labels'
    if not old.exists() and not old.is_symlink():
        return
    acq.check_plain(old)
    for src,dst in [(old/'metadata',root/'enhancements/metadata'),
                    (old/'recovered_datasets',root/'archived/recovered_datasets')]:
        if not src.exists() and not src.is_symlink():
            continue
        acq.check_plain(src)
        if not src.is_dir() or dst.exists() or dst.is_symlink():
            raise FileExistsError(f'Cannot safely migrate {src} to {dst}; preserve both and review')
        # A previous interrupted publication must be resolved before relocation.
        if any(p.name=='.write_lock' or p.name.startswith('.stage-') for p in src.rglob('*')):
            raise RuntimeError(f'Unfinished metadata publication under {src}')
        acq.check_plain(dst.parent)
    for src,dst in [(old/'metadata',root/'enhancements/metadata'),
                    (old/'recovered_datasets',root/'archived/recovered_datasets')]:
        if src.exists():
            acq.publish_directory(src,dst)
    if not any(old.iterdir()):
        old.rmdir()


def read_split_lock(path):
    """Validate the legacy policy digest and exact, unique TEST membership."""
    path=Path(path); acq.check_plain(path)
    data=json.loads(path.read_text(encoding='utf-8'))
    keys=('revision','parents','config','class_allowlist')
    payload={k:data[k] for k in keys}
    sig=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    ids=data['test_observation_ids']
    if data['signature']!=sig or not isinstance(ids,list) or len(ids)!=len(set(ids)) or not all(isinstance(x,str) and x for x in ids) or len(ids)!=data['config']['test_observations']:
        raise ValueError(f'Invalid frozen split lock: {path}')
    return data


def stage_prior_split(root, output_root, *, import_lock=None):
    """Stage exact membership for revalidation on new ETL lineage.

    Never silently choose between distinct historical TEST populations. The
    benchmark independently verifies every current constraint before publication.
    """
    root=Path(root).resolve(); output_root=Path(output_root).resolve()
    folder=output_root/'benchmark'; current=folder/'static_split_lock.json'
    staged=folder/'import_split_lock.json'
    if current.exists():
        if import_lock is not None and set(read_split_lock(current)['test_observation_ids'])!=set(read_split_lock(import_lock)['test_observation_ids']):
            raise ValueError('Requested import differs from current frozen split')
        return
    if staged.exists():
        if import_lock is not None and set(read_split_lock(staged)['test_observation_ids'])!=set(read_split_lock(import_lock)['test_observation_ids']):
            raise ValueError('Requested import differs from staged frozen split')
        return
    candidates=[Path(import_lock).resolve()] if import_lock is not None else sorted(
        list((root/'outputs/prepared').glob('run-*/benchmark/static_split_lock.json'))+
        list((root/'enhancements/outputs/prepared').glob('run-*/benchmark/static_split_lock.json')))
    candidates=[p for p in candidates if p.resolve()!=current.resolve()]
    if not candidates:
        return
    memberships=[frozenset(read_split_lock(p)['test_observation_ids']) for p in candidates]
    if len(set(memberships))!=1:
        raise ValueError('Multiple historical TEST memberships; choose one explicitly with --import-lock')
    folder.mkdir(parents=True,exist_ok=True); acq.check_plain(folder)
    with staged.open('xb') as f:
        f.write(candidates[0].read_bytes())
