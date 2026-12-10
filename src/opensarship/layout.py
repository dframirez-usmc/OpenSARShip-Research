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


def migrate_historical_products(root):
    """Relocate verified historical products; archive path-bound legacy ETL unchanged.

    Idempotent: a verified identical destination is already migrated; conflicts
    fail closed. Existing active preparation remains where its receipts bind it.
    """
    from .split_exports import verify_manifest
    root=Path(root).resolve()
    def check_existing(path):
        # lstat (via check_plain) refuses links/reparse points even if dangling.
        # Missing optional paths are normal in a fresh checkout.
        try: acq.check_plain(path)
        except FileNotFoundError: pass

    for old,new,pattern in (("enhancements/tasks/vqa_inputs","outputs/experimental_split","v*/v*/*"),
                            ("enhancements/tasks/vqa","outputs/vqa","v*/*")):
        base=root/old
        for node in reversed((base,*base.parents)):
            if node==root or node.is_relative_to(root): check_existing(node)
        if not base.exists(): continue
        if not base.is_dir(): raise ValueError(f"Historical product base is not a directory: {base}")
        for src in sorted(base.glob(pattern)):
            if not src.is_dir() or src.name.startswith("."): continue
            if not (src/"manifest.json").is_file(): continue
            for node in (*src.parents,src,*src.rglob("*")):
                if node==root or node.is_relative_to(root): acq.check_plain(node)
            raw=json.loads((src/"manifest.json").read_text(encoding="utf-8"))
            if raw["schema"] not in ("opensarship-split-parquet-v1","opensarship-vqa-parquet-v1","opensarship-vqa-parquet-v2","opensarship-vqa-parquet-v3"):
                raise ValueError("Unknown historical product schema")
            verify_manifest(src,raw["schema"])
            dst=root/new/src.relative_to(base)
            for node in (*dst.parents,dst):
                if node==root or node.is_relative_to(root): check_existing(node)
            if dst.exists():
                verify_manifest(dst,raw["schema"])
                # Preserve both if manifests differ. No historical product deletion.
                if (dst/"manifest.json").read_bytes()!=(src/"manifest.json").read_bytes():
                    raise FileExistsError(f"Different historical product at {dst}")
                continue
            dst.parent.mkdir(parents=True,exist_ok=True)
            acq.publish_directory(src,dst)
            print(f"Historical product migrated:\n\n{dst.resolve()}\n",flush=True)
    legacy=root/"outputs/prepared"
    if legacy.exists() or legacy.is_symlink():
        acq.check_plain(legacy)
        for node in legacy.rglob("*"): acq.check_plain(node)
        archive=root/"archived/legacy_preparation"
        check_existing(archive.parent);check_existing(archive)
        pointer=root/"outputs/latest_prepared.json"
        check_existing(pointer)
        if pointer.exists() and not pointer.is_file(): raise ValueError("Unexpected historical preparation pointer type")
        archive.mkdir(parents=True,exist_ok=True)
        import tempfile
        run=Path(tempfile.mkdtemp(prefix="run-",dir=archive))
        # Never fabricate rewritten checkpoint provenance: preserve old bytes.
        acq.publish_directory(legacy,run/"prepared")
        if pointer.is_file():
            acq.check_plain(pointer);pointer.rename(run/"latest_prepared.json")
        print(f"Path-bound historical ETL archived (rebuild via setup):\n\n{run.resolve()}\n",flush=True)
