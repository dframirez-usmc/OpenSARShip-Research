"""Manifest-scoped source discovery for the canonical research ETL.

User additions are never scientific source files unless separately ingested by
an enrichment workflow. Exact relative names, not extensions, define scope.
"""
from pathlib import Path, PurePosixPath
from collections import defaultdict
from .acquisition import check_plain, walk_sorted


def canonical_walk(config, dataset_name, *, manifest=None):
    """Yield the same directory/file structure as a canonical-only tree.

    Inspect actual directory entries (including case) and reject missing or
    unsafe expected entries. Ignore extra regular files and subtrees; setup's
    independent complete scan records them and checks expected SHA-256 values.
    """
    from .preparation import load_preparation_manifest, ROOT_NAMES
    if manifest is None:
        manifest = load_preparation_manifest(config.code_root)
    root = config.dataset_paths[dataset_name]
    check_plain(root)
    if ROOT_NAMES.get(root.name) != dataset_name:
        raise ValueError(f'Canonical source root name differs: {root}')
    prefix = root.name + '/'
    expected = {r[len(prefix):] for r in manifest.after if r.startswith(prefix)}
    if not expected:
        raise ValueError(f'No canonical files for {dataset_name}')
    files_by_dir = defaultdict(set)
    dirs_by_dir = defaultdict(set)
    for rel in expected:
        p = PurePosixPath(rel)
        files_by_dir[p.parent.as_posix()].add(p.name)
        for parent in p.parents:
            if parent.as_posix() != '.':
                dirs_by_dir[parent.parent.as_posix()].add(parent.name)
    seen = set()
    def fail(exc): raise exc
    for folder, dirs, names in walk_sorted(root, fail):
        check_plain(folder)
        relative = folder.relative_to(root).as_posix()
        wanted_dirs = dirs_by_dir[relative]
        wanted_files = files_by_dir[relative]
        missing = (wanted_dirs - set(dirs)) | (wanted_files - set(names))
        if missing:
            raise ValueError(f'Missing canonical entries under {folder}: {sorted(missing)[:10]}')
        dirs[:] = [d for d in dirs if d in wanted_dirs]
        for d in dirs:
            check_plain(folder / d)
        names = sorted(wanted_files)
        for name in names:
            p = folder / name
            check_plain(p)
            if not p.is_file():
                raise ValueError(f'Expected a regular canonical file: {p}')
            seen.add(p.relative_to(root).as_posix())
        yield folder, dirs, names
    if seen != expected:
        raise ValueError(f'Canonical file coverage mismatch: {dataset_name}')
