"""Canonical three-archive preparation workflow shared by scripts and notebooks.

Only trusted archives and the reviewed, content-addressed transformation are
accepted. Reports/outputs are disposable; the pinned manifest lives in Git.
Only manifest-defined source files enter scientific processing. A finalized
source tree must exactly match the approved paths and content hashes.
"""
from __future__ import annotations
import csv
import gzip
import hashlib
import json
import tempfile
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import pandas as pd
from . import acquisition as acq
from .structural_repair import repair_dataset
from .filename_transaction import run_transaction, exact_path, read_audit
from .standardization import make_audit, save_reports, snapshot
from .reference_capture import digest_rows, snapshot_manifest, compare_reference, expected_counts, FILE_COLUMNS
from .pipeline import RunConfig, load_tables, sha256_file, _verify_checkpoint, _identity, build_benchmark, checkpoint_identity_matches
from .runtime import progress, log
from .layout import migrate_legacy_layout, migrate_historical_products, stage_prior_split
from .width_migration import (derive_width_manifest, apply_width_migration, UnverifiedXML,
                              LEGACY_FIELD, WIDTH_FIELD, SCHEMA as WIDTH_SCHEMA)

REQUIRED_ARCHIVES = tuple(acq.SOURCE_NAMES[k] for k in acq.DEFAULT_SOURCES)
MANIFEST = 'tests/reference_snapshots/preparation_manifest.csv.gz'
LEGACY_REFERENCE = 'tests/reference_snapshots/standardized_consolidated.json'
REFERENCE = 'tests/reference_snapshots/standardized_width.json'
LEGACY_REFERENCE_SHA256 = '7db40173bc51188e3b7a3485f99b432d52b7238c5a80898d964081ef6ae795cd'
MANIFEST_SHA256 = 'ec0db40c1d2081ee8294c0bf4ebc8f1f0bc00308b5adae3be0df79db5ac11471'
ROOT_NAMES = {'OpenSARShip_1':'OpenSARShip-1','OpenSARShip_2':'OpenSARShip-2','OpenSARShip_uint8':'OpenSARShip-uint8'}

@dataclass(frozen=True)
class PreparationManifest:
    rows: tuple
    metadata: dict
    before: dict
    after: dict


def load_preparation_manifest(root):
    """Pinned map from the repaired original distribution to the final layout."""
    p=Path(root)/MANIFEST
    meta=json.loads(p.with_name('preparation_manifest.json').read_text(encoding='utf-8'))
    if meta['schema']!='opensarship-preparation-v1' or sha256_file(p)!=MANIFEST_SHA256 or meta['manifest_sha256']!=MANIFEST_SHA256:
        raise ValueError('Preparation manifest does not match the reviewed release')
    with gzip.open(p,'rt',encoding='utf-8',newline='') as f:
        rows=tuple(csv.DictReader(f))
    before={}; after={}; folded=set(); old_folded=set()
    import re, unicodedata
    def safe(rel):
        parts=acq.safe_parts(rel)
        if '/'.join(parts)!=rel or parts[0] not in ROOT_NAMES or len(parts)<2:
            raise ValueError(f'Invalid manifest path: {rel}')
        return unicodedata.normalize('NFC',rel).casefold()
    for r in rows:
        old,new=r['original'],r['destination']; value=(int(r['size_bytes']),r['sha256'])
        if value[0]<0 or not re.fullmatch(r'[a-f0-9]{64}',value[1]): raise ValueError('Invalid manifest file identity')
        k=safe(old)
        if k in old_folded: raise ValueError('Duplicate manifest input')
        old_folded.add(k); before[old]=value
        if new:
            k=safe(new)
            if k in folded: raise ValueError('Duplicate manifest output')
            folded.add(k); after[new]=value
        elif r['file_kind']!='documentation' or PurePosixPath(old).name.casefold()!='readme.pdf':
            raise ValueError('Only duplicate README files may be removed')
    for r in rows:
        if not r['destination'] and after.get(r['original'].split('/')[0]+'/ReadMe.pdf')!=before[r['original']]:
            raise ValueError('Duplicate README does not match canonical copy')
    if len(before)!=meta['input_files'] or len(after)!=meta['output_files'] or len(before)!=119700 or len(after)!=119660:
        raise ValueError('Preparation manifest population mismatch')
    # Recompute the canonical file digest, not just the container hash.
    file_rows=[dict(dataset=ROOT_NAMES[r['destination'].split('/')[0]],original_relative_path=r['destination'].split('/',1)[1],size_bytes=r['size_bytes'],sha256=r['sha256'],file_kind=r['file_kind']) for r in rows if r['destination']]
    if digest_rows(pd.DataFrame(file_rows),FILE_COLUMNS,['dataset','original_relative_path'])!=meta['expected_file_inventory']:
        raise ValueError('Preparation manifest file fingerprint mismatch')
    reference=json.loads((Path(root)/LEGACY_REFERENCE).read_text(encoding='utf-8'))
    if hashlib.sha256(json.dumps(reference,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()!=LEGACY_REFERENCE_SHA256:
        raise ValueError('Historical scientific reference no longer matches the approved anchor')
    if (reference.get('schema')!='opensarship-standardized-reference-v1'
            or reference.get('reference_profile')!='standardized_consolidated'
            or reference.get('file_inventory')!=meta['expected_file_inventory']
            or reference.get('counts')!={**expected_counts('standardized_consolidated'),'repaired_callsign_placeholders':14}):
        raise ValueError('Approved reference and preparation manifest disagree')
    return PreparationManifest(rows,meta,before,after)


def verify_archives(root, *, assume_yes=False, offline=False):
    """Validate all cached originals; ask once for missing/corrupt replacements."""
    downloads=acq.filesystem_root(Path(root))/'downloads'
    downloads.mkdir(exist_ok=True); acq.check_plain(downloads)
    verified={}; invalid=[]; missing=[]
    for name in REQUIRED_ARCHIVES:
        p=downloads/name
        if p.exists() or p.is_symlink():
            acq.check_plain(p)
            if not p.is_file(): raise ValueError(f'Archive path is not a regular file: {p}')
            record=acq.sha256_archive(p)
            if record['sha256']==acq.REFERENCE[name]['sha256']:
                acq.check_zip(p); verified[name]=record
            else:
                log(f'Checksum mismatch: {name} — replacement required'); invalid.append(name)
        else: missing.append(name)
    needed=[n for n in REQUIRED_ARCHIVES if n in invalid+missing]
    if needed:
        if offline: raise ValueError('Missing or invalid required local ZIPs: '+', '.join(needed))
        if not acq.confirm_download(needed,assume_yes=assume_yes): raise RuntimeError('Download cancelled; dataset unchanged')
        quarantine=None
        if invalid:
            quarantine=Path(tempfile.mkdtemp(prefix='invalid-archives-',dir=downloads))
        for name in needed:
            if name in invalid:
                (downloads/name).rename(quarantine/name)
            p=acq.download(name,downloads,expected_sha256=acq.REFERENCE[name]['sha256'])
            record=acq.sha256_archive(p)
            if record['sha256']!=acq.REFERENCE[name]['sha256']: raise ValueError(f'Archive checksum mismatch: {name}')
            verified[name]=record
    records=[verified[n] for n in REQUIRED_ARCHIVES]
    acq.write_checksums(downloads,records)
    log('Required original archives: 3/3 SHA-256 verified')
    return records


def scan_dataset(dataset, expected, *, allow_extras=False):
    """Inventory first, then verify every expected file, regardless of counts.

    Extra regular files/directories do not satisfy missing manifest entries.
    With allow_extras they are recorded but cannot invalidate a complete corpus.
    Staged construction retains the default strict, exact-tree verification.
    """
    dataset=Path(dataset)
    files={}; dirs=set()
    if dataset.exists() or dataset.is_symlink():
        acq.check_plain(dataset)
        if not dataset.is_dir(): raise ValueError('Managed dataset path is not a directory')
        def fail(exc): raise exc
        for folder,subdirs,names in acq.walk_sorted(dataset,fail):
            for name in subdirs+names:
                p=folder/name; acq.check_plain(p); rel=p.relative_to(dataset).as_posix()
                if name in subdirs: dirs.add(rel)
                elif p.is_file(): files[rel]=p
                else: raise ValueError(f'Nonregular file in managed dataset: {p}')
    expected_dirs={p.as_posix() for r in expected for p in PurePosixPath(r).parents if p.as_posix()!='.'}
    missing=sorted(expected.keys()-files.keys()); unexpected=sorted(files.keys()-expected.keys()); changed=[]
    log(f'File count: {len(files):,} present; {len(expected):,} canonical expected')
    if len(files)!=len(expected):
        log('Count differs — checking canonical membership and bytes independently.')
    common=sorted(expected.keys()&files.keys())
    from .runtime import ordered_map
    def differs(rel):
        p=files[rel]; size,digest=expected[rel]; before=acq.fingerprint(p)
        return before['size_bytes']!=size or acq.hash_file(p)!=digest or acq.fingerprint(p)!=before
    checks = progress(ordered_map(differs, common), total=len(common), desc='Verify canonical file SHA-256')
    changed = [rel for rel, mismatch in zip(common, checks, strict=True) if mismatch]
    missing_dirs=sorted(expected_dirs-dirs); extra_dirs=sorted(dirs-expected_dirs)
    complete=not (missing or changed or missing_dirs)
    exact=complete and not (unexpected or extra_dirs)
    result={'missing':missing,'unexpected':unexpected,'changed':changed,
            'missing_directories':missing_dirs,'unexpected_directories':extra_dirs,
            'expected_files':len(expected),'observed_files':len(files),
            'verified_expected_files':len(common)-len(changed),
            'canonical_complete':complete,'exact_matches':exact,
            'matches':complete if allow_extras else exact}
    return result


def inspect_width_dataset(dataset, legacy):
    """Verify all non-XML files, and accept only pinned or reversibly migrated XML.

    The initial scan uses the historical file identities. A changed XML is
    accepted only when the exact inverse transformation matches those identities.
    """
    diff=scan_dataset(dataset,legacy.after,allow_extras=True)
    xml_paths={r['destination'] for r in legacy.rows if r['file_kind']=='xml' and r['destination']}
    if diff['missing'] or diff['missing_directories'] or set(diff['changed'])-xml_paths:
        return diff,None,[]
    try:
        current,pending=derive_width_manifest(dataset,legacy)
    except (FileNotFoundError,UnverifiedXML):
        return diff,None,[]
    # All paths and bytes are now independently verified against the old anchor
    # or its unique deterministic transformation. Only pending XML differs from
    # the new schema. Extras have no effect on canonical completeness.
    diff.update(changed=sorted(pending),verified_expected_files=len(current.after)-len(pending),
                canonical_complete=not pending,matches=not pending,
                exact_matches=not(pending or diff['unexpected'] or diff['unexpected_directories']),
                legacy_or_width_schema_verified=True,xml_files_pending_migration=len(pending))
    return diff,current,pending


def audit_dataset(root):
    """Read-only verification against the current XML schema and original anchor."""
    root=Path(root).expanduser().resolve()
    diff,_,_=inspect_width_dataset(root/'dataset',load_preparation_manifest(root))
    return diff


def require_dataset(dataset,expected,*,allow_extras=False):
    result=scan_dataset(dataset,expected,allow_extras=allow_extras)
    if not result['matches']:
        counts={k:len(v) for k,v in result.items() if isinstance(v,list)}
        raise ValueError(f'Dataset does not match pinned manifest: {counts}')
    return result


def extract_verified(root, stage, report, records, sevenzip=None):
    """Reuse original safe extractor, with strict pinned archive hashes."""
    root=acq.filesystem_root(root); stage=acq.filesystem_root(stage); report=acq.filesystem_root(report)
    stage.mkdir(); report.mkdir()
    args=SimpleNamespace(sevenzip=acq.check_sevenzip(sevenzip),keep_nested=False,verify_existing=True)
    run=acq.Setup(root,stage,stage,report,args)
    for name in REQUIRED_ARCHIVES:
        p=root/'downloads'/name
        if acq.hash_file(p)!=acq.REFERENCE[name]['sha256']: raise ValueError(f'Archive changed before extraction: {name}')
        run.process(p,stage/p.stem,primary=True)
    for r in run.results:
        if r['primary'] and r['sha256']!=acq.REFERENCE[PurePosixPath(r['archive']).name]['sha256']:
            raise ValueError('Primary archive changed during extraction')
    hashes=run.write_reports(); inv=acq.write_inventory(stage,report)
    nested=[r for r in run.results if not r['primary']]
    if inv['inventory_errors'] or inv['remaining_rar_archives'] or inv['remaining_zip_archives'] or inv['counts'].get('file')!=119700 or len(nested)!=87:
        raise ValueError('Extracted dataset differs from known source population')
    for name in REQUIRED_ARCHIVES:
        ref=acq.REFERENCE[name]; stem=Path(name).stem
        if inv['by_source_archive'].get(stem,{}).get('file')!=ref['files']: raise ValueError(f'Unexpected extracted population: {stem}')
    acq.atomic_json(report/'dataset_inventory_summary.json',{'complete':True,'all_archive_formats_processed':True,'selected_archives':list(REQUIRED_ARCHIVES),'keep_nested':False,'download_checksums':records,'nested_archive_hash_summary':hashes,**inv})


def replay_standardization(stage, manifest, work, report):
    """Only replay an already approved byte-identical input. No new inference."""
    require_dataset(stage,manifest.before)
    plan=[]
    for r in manifest.rows:
        old,new=r['original'],r['destination']; size,digest=manifest.before[old]
        if old==new: continue
        if new:
            op='readme_consolidation' if r['file_kind']=='documentation' else 'rename'
        else: new=old.split('/')[0]+'/ReadMe.pdf'; op='readme_duplicate'
        plan.append(dict(original=old,destination=new,sha256=digest,size_bytes=size,operation=op,publish=bool(r['destination'])))
    # The existing transaction engine handles case-only renames and rollback.
    # Work on the private build, not the current user's published dataset.
    report.mkdir()
    run_transaction(stage,work,plan,lambda:require_dataset(stage,manifest.after),report)


def validate_scientific_audit(cfg,audit,manifest,root):
    """Verify current ETL accounting and immutable source inventory; compare historical semantics."""
    if not audit.original_relative_path.eq(audit.proposed_relative_path).all() or audit.status.eq('blocked').any():
        raise ValueError('Final filename audit is not idempotent')
    compiled=load_tables(cfg,7,['df_compiled','df_compiled_images'])
    char=load_tables(cfg,8,['df_image_characteristics'])['df_image_characteristics']
    observed=snapshot_manifest(audit,compiled['df_compiled'],compiled['df_compiled_images'],char,profile='standardized_consolidated',strict_counts=False)
    ships=load_tables(cfg,4,['df_ships'])['df_ships']
    n=int(ships.flag_callsign_repaired_placeholder.sum())
    observed['counts']['repaired_callsign_placeholders']=n
    if observed['file_inventory']!=manifest.metadata['expected_file_inventory']:
        raise ValueError('Final scientific inventory differs from pinned file manifest')
    stable=manifest.metadata['expected_stable_image_links']
    stable_matches=digest_rows(audit.loc[audit.file_kind.eq('image')],stable['columns'],['dataset','original_relative_path'])==stable
    historical=json.loads((Path(root)/LEGACY_REFERENCE).read_text(encoding='utf-8'))
    equivalent={**observed,'file_inventory':historical['file_inventory'],
                'image_associations':digest_rows(audit.loc[audit.file_kind.eq('image')].rename(columns={WIDTH_FIELD:LEGACY_FIELD}),
                    historical['image_associations']['columns'],['dataset','original_relative_path'])}
    historical_differences=compare_reference(historical,equivalent)
    observed['width_migration']=manifest.metadata['width_migration']
    ref=Path(root)/REFERENCE
    # A missing committed baseline is not permission to generate a new golden reference.
    pinned=json.loads(ref.read_text(encoding='utf-8'))
    if pinned['file_inventory']!=observed['file_inventory'] or pinned.get('width_migration')!=observed['width_migration']:
        raise ValueError('Current canonical source fingerprint mismatch')
    differences=compare_reference(pinned,observed)
    observed['canonical_source_verified']=True
    observed['developmental_accounting_verified']=True
    observed['approved_reference_status']='REVIEW' if differences else 'PASSED'
    observed['historical_scientific_equivalence']='REVIEW' if historical_differences or not stable_matches else 'PASSED'
    observed['historical_stable_links_match']=stable_matches
    observed['reference_differences']=differences
    observed['historical_reference_differences']=historical_differences
    observed['count_deltas']={k:{'reference':v,'observed':observed['counts'].get(k)} for k,v in pinned['counts'].items() if observed['counts'].get(k)!=v}
    if differences or historical_differences or not stable_matches:
        log('Developmental scientific reference deviation (review, not golden promotion): '+', '.join(sorted(set(differences+historical_differences+([] if stable_matches else ['stable_image_links'])))))
    return observed


_reconstruction = ContextVar("opensarship_isolated_preparation", default=None)


def _prepare_etl(root, output, audit_dir):
    """Run the same scientific ETL for publication and isolated comparison."""
    cfg=RunConfig(root/"dataset",output,code_root=root,reference_policy='warn',reference_profile='standardized_consolidated',canonical_inventory=True)
    initial,dirs=snapshot(cfg,check_xml=True)
    audit,details=make_audit(cfg,initial,dirs)
    audit_dir.mkdir()
    save_reports(audit,audit_dir,details)
    audit,_,sha=read_audit(audit_dir)
    return cfg, audit, sha


@contextmanager
def isolated_preparation(source, workspace, *, fingerprints=None):
    """Use pinned checkpoints for migration parity or rebuild from golden files for repeatability."""
    source, workspace = Path(source).resolve(), Path(workspace).resolve()
    if source == workspace or any(workspace.iterdir()) or _reconstruction.get() is not None:
        raise ValueError("Expected a fresh, empty reconstruction workspace")
    if fingerprints is None:
        cfg, observed = require_finalized_dataset(source, return_scientific_audit=True)
        owner = source
    else:
        diff, manifest, pending = inspect_width_dataset(source/"dataset", load_preparation_manifest(source))
        if not diff["exact_matches"] or manifest is None or pending:
            raise ValueError("Expected the exact golden dataset for independent reconstruction")
        output = workspace/"prepared"
        output.mkdir()
        cfg, audit, _ = _prepare_etl(source, output, workspace/"audit")
        observed = validate_scientific_audit(cfg, audit, manifest, source)
        if observed["approved_reference_status"] != "PASSED" or any(
                observed[k]["sha256"] != v for k,v in fingerprints.items()):
            raise ValueError("Independent preparation differs from the verified source")
        owner = None  # No published pointer exists for this temporary ETL.
    token = _reconstruction.set((workspace, owner, cfg, observed))
    try:
        yield cfg, observed
    finally:
        _reconstruction.reset(token)


@contextmanager
def canonical_preparation(root, stages):
    """Share only this invocation's verified source with nested enhancement generators."""
    root = Path(root).resolve()
    if _reconstruction.get() is not None:
        raise ValueError("Nested preparation is prohibited")
    with stages("Golden dataset and preparation"):
        cfg, observed, mode = prepare_dataset(root, canonical_only=True, offline=True, _details=True)
        if observed["approved_reference_status"] != "PASSED":
            raise ValueError("Scientific reference requires review")
        print("Preparation | "+mode, flush=True)
    token = _reconstruction.set((root, root, cfg, observed))
    try:
        yield cfg, observed, mode
    finally:
        _reconstruction.reset(token)


def latest_prepared(root):
    """Read a committed prepared output pointer, validating checkpoint lineage."""
    binding = _reconstruction.get()
    if binding and Path(root).resolve() == binding[0]:
        if binding[1] is None:
            return binding[2], None, None
        root = binding[1]
    root=Path(root).resolve(); pointer=root/'enhancements/outputs/latest_prepared.json'
    record=json.loads(pointer.read_text(encoding='utf-8'))
    if not record.get('complete') or record['manifest_sha256']!=MANIFEST_SHA256 or record.get('width_schema')!=WIDTH_SCHEMA or not (root/REFERENCE).is_file(): raise ValueError('Prepared dataset receipt is not current')
    path=root/record['output_root']; report=root/record['audit_root']
    if not path.resolve().is_relative_to((root/'enhancements/outputs/prepared').resolve()) or not report.resolve().is_relative_to((root/'reports/preparation').resolve()):
        raise ValueError('Prepared receipt paths escape their expected roots')
    cfg=RunConfig.from_output(path)
    if cfg.data_root!=root/'dataset' or cfg.reference_policy not in ('strict','warn') or cfg.reference_profile!='standardized_consolidated' or not cfg.canonical_inventory: raise ValueError('Prepared checkpoint configuration differs')
    for phase in range(2,10):
        receipt=_verify_checkpoint(cfg,phase)
        if not checkpoint_identity_matches(receipt['identity'],_identity(cfg,phase,{})): raise ValueError('Prepared ETL code/configuration changed; run setup_dataset.py')
    audit,info,sha=read_audit(report)
    if sha!=record['audit_sha256'] or Path(info['etl_output_root']).resolve()!=cfg.output_root: raise ValueError('Prepared audit lineage mismatch')
    for phase in range(2,10):
        if sha256_file(cfg.checkpoint(phase))!=info['etl_checkpoint_sha256'][str(phase)]: raise ValueError('Prepared audit checkpoint differs')
    return cfg,audit,record


def prepare_dataset(root, *, assume_yes=False, offline=False, sevenzip=None, canonical_only=False, _details=False):
    """Converge on the canonical corpus, then create/reuse one final ETL.

    No source selection or apply flags. Never overwrite a previous dataset until
    a fully verified replacement exists. Roll back publication on ordinary
    failures; interrupted work is retained for inspection.
    canonical_only verifies an existing current canonical tree and rebuilds only
    derived ETL/audit products. It never accesses archives or repairs sources.
    """
    root=Path(root).expanduser().resolve(); legacy=load_preparation_manifest(root)
    for name in ('setup_work','fix_work','rename_work','prepare_work'):
        if (root/name).exists() or (root/name).is_symlink(): raise RuntimeError(f'Unfinished or concurrent operation: {root/name}; preserve for recovery')
    if canonical_only and not (root/REFERENCE).is_file():
        raise FileNotFoundError('Canonical-only setup requires the committed scientific reference')
    work=root/'prepare_work'; work.mkdir(); dataset=root/'dataset'
    report=None; backup=work/'previous_dataset'; stage=work/'dataset'; verified=False; publication_started=False; preserve_work=False
    try:
        for name in ('reports','enhancements','archived'):
            p=root/name; p.mkdir(exist_ok=True); acq.check_plain(p)
        if not canonical_only: migrate_legacy_layout(root)
        outputs=root/'enhancements/outputs'; outputs.mkdir(exist_ok=True); acq.check_plain(outputs)
        parent=root/'reports/preparation'; parent.mkdir(exist_ok=True); acq.check_plain(parent)
        report=Path(tempfile.mkdtemp(prefix='run-',dir=parent))
        if canonical_only:
            log('\nStep 1 of 4: Canonical-only preparation; archive access disabled')
            records=[]
            acq.atomic_json(report/'preparation_mode.json',{'canonical_only':True,'archives_verified':False,'source_repair_authorized':False})
        else:
            log('\nStep 1 of 4: Verify all three required original ZIPs')
            records=verify_archives(root,assume_yes=assume_yes,offline=offline)
        log('\nStep 2 of 4: Validate canonical dataset')
        diff,manifest,pending=inspect_width_dataset(dataset,legacy); acq.atomic_json(report/'initial_dataset_validation.json',diff)
        log(f"Canonical files verified: {diff['verified_expected_files']:,}/{diff['expected_files']:,}; additional files: {len(diff['unexpected']):,}")
        if canonical_only and (not diff['exact_matches'] or manifest is None or pending):
            raise ValueError('Canonical-only setup requires the exact current golden dataset; no source repair or archive access authorized. See initial_dataset_validation.json.')
        if manifest is not None and (diff['unexpected'] or diff['unexpected_directories']):
            raise ValueError('Golden dataset contains extra files/directories. See initial_dataset_validation.json; relocate them outside dataset/ and rerun setup_dataset.py. Nothing was removed.')
        if diff['matches']:
            acq.atomic_json(report/'xml_width_migration.json',manifest.metadata['width_migration'])
            acq.atomic_json(report/'final_dataset_validation.json',diff)
            log('Existing dataset matches every approved path and content hash. No extraction or renaming needed.')
            try: cfg,audit,receipt=latest_prepared(root)
            except (FileNotFoundError,ValueError,KeyError,RuntimeError) as exc:
                log('Rebuilding derived ETL | '+type(exc).__name__ if _details else f'Existing preparation unavailable or incompatible: {exc}. Rebuilding derived ETL.')
                cfg=None
            if cfg is not None:
                log('\nStep 3 of 4: Verify existing scientific ETL')
                log('Compatible ETL checkpoints found. Image reprocessing skipped.')
                log('\nStep 4 of 4: Validate final scientific reference')
                observed=validate_scientific_audit(cfg,audit,manifest,root)
                acq.atomic_json(report/'scientific_validation.json',observed)
                log('Scientific accounting verified. Historical comparison: '+observed.get('approved_reference_status','PASSED')+'. Canonical dataset ready.')
                if not canonical_only: migrate_historical_products(root)
                print(f'Preparation report:\n\n{report.resolve()}\n',flush=True)
                return (cfg, observed, "verified reuse") if _details else cfg
        else:
            if manifest is not None:
                log(f'Verified prior dataset; migrating {len(pending):,} XML documents in a private copy. No archive extraction required.')
                # Keep all regular user files and directories in the copy.
                # Independent copies, not hard links to the recovery tree.
                shutil.copytree(acq.filesystem_root(dataset),acq.filesystem_root(stage))
                manifest,pending=derive_width_manifest(stage,legacy)
            else:
                log('Dataset differs from canonical layout. Building a complete verified replacement in private staging.')
                extraction=work/'reports'
                extract_verified(root,stage,extraction,records,sevenzip=sevenzip)
                if repair_dataset(work)!=0: raise RuntimeError('Structural repair left unresolved defects; dataset unchanged')
                replay_standardization(stage,legacy,work/'rename_work',extraction/'standardization')
                # Preserve structural provenance independently of disposable staging.
                extraction.rename(report/'build_reports')
                manifest,pending=derive_width_manifest(stage,legacy)
            apply_width_migration(stage,legacy,manifest,pending)
            final_diff=require_dataset(stage,manifest.after,allow_extras=False)
            acq.atomic_json(report/'final_dataset_validation.json',final_diff)
            acq.atomic_json(report/'xml_width_migration.json',manifest.metadata['width_migration'])
            had_original=dataset.exists()
            # Preserve the entire old tree, including arbitrary user additions
            # and modified expected files, by a same-volume directory rename.
            # The backup remains outside the canonical source roots permanently
            # on success, and is restored by the existing rollback on failure.
            if had_original:
                recovery=root/'archived/recovered_datasets'
                recovery.mkdir(exist_ok=True); acq.check_plain(recovery)
                backup=Path(tempfile.mkdtemp(prefix='run-',dir=recovery))/'dataset'
            acq.atomic_json(work/'publication.json',{'dataset':str(dataset),'backup':str(backup),'stage':str(stage),'report':str(report),'had_original':had_original,'state':'prepared'})
            publication_started=True
            if had_original:
                acq.publish_directory(dataset,backup)
            acq.publish_directory(stage,dataset)
        log('\nStep 3 of 4: Run the final scientific ETL on canonical paths')
        out_parent=root/'enhancements/outputs/prepared'; out_parent.mkdir(exist_ok=True); acq.check_plain(out_parent)
        output=Path(tempfile.mkdtemp(prefix='run-',dir=out_parent))
        audit_dir=report/'final_audit'
        cfg,audit,sha=_prepare_etl(root,output,audit_dir)
        log('\nStep 4 of 4: Validate final scientific reference')
        observed=validate_scientific_audit(cfg,audit,manifest,root)
        acq.atomic_json(report/'scientific_validation.json',observed)
        if backup.exists():
            preservation={
                'backup':backup.relative_to(root).as_posix(),
                'original_files':diff['observed_files'],
                'unexpected_files':len(diff['unexpected']),
                'changed_expected_files':len(diff['changed']),
                'note':'Entire prior dataset preserved; not automatically ingested as labels.'}
            acq.atomic_json(backup.parent/'preservation.json',preservation)
            acq.atomic_json(report/'preserved_dataset.json',preservation)
            log(f'Previous dataset preserved at: {backup}')
        # Mark the validated publication. Previous datasets are retained outside
        # work/; a hard interruption still requires inspecting the journal.
        acq.atomic_json(work/'verified.json',{'complete':True,'audit_sha256':sha})
        verified=True
        acq.atomic_json(root/'enhancements/outputs/latest_prepared.json',{'complete':True,'manifest_sha256':MANIFEST_SHA256,'width_schema':WIDTH_SCHEMA,'output_root':output.relative_to(root).as_posix(),'audit_root':audit_dir.relative_to(root).as_posix(),'audit_sha256':sha})
        log('Canonical dataset ready.')
        if not canonical_only: migrate_historical_products(root)
        print(f'Preparation report:\n\n{report.resolve()}\n\nPrepared ETL:\n\n{output.resolve()}\n',flush=True)
        return (cfg, observed, "rebuilt") if _details else cfg
    except BaseException as exc:
        # Report failures best-effort; an unavailable report directory must not
        # prevent rollback. Infer rename state from surviving filesystem paths.
        if report is not None:
            try: acq.atomic_json(report/'preparation_failure.json',{'complete':False,'error':str(exc)})
            except OSError: pass
        if publication_started and not verified:
            preserve_work=True
            try:
                if not stage.exists() and dataset.exists():
                    acq.publish_directory(dataset,work/'failed_dataset')
                if backup.exists():
                    acq.publish_directory(backup,dataset)
                preserve_work=False
            except BaseException as rollback:
                raise RuntimeError(f'Publication rollback incomplete; preserve {work}') from rollback
        raise
    finally:
        if not preserve_work and (not backup.exists() or verified):
            acq.cleanup_owned(work)
        else:
            log(f'WARNING: preserve {work}; publication recovery is required')


def require_finalized_dataset(root, *, offline=True, assume_yes=False, sevenzip=None, return_scientific_audit=False):
    """Read-only integrity gate for enhancement and experimental workflows.

    Legacy keyword arguments are accepted for compatibility; this function
    never downloads, repairs, migrates or creates source data.
    """
    root=Path(root).expanduser().resolve()
    binding = _reconstruction.get()
    if binding and root == binding[0]:
        return binding[2:] if return_scientific_audit else binding[2]
    for name in ('setup_work','fix_work','rename_work','prepare_work'):
        if (root/name).exists() or (root/name).is_symlink():
            raise RuntimeError(f'Unfinished or concurrent setup: {root/name}')
    if not (root/REFERENCE).is_file():
        raise FileNotFoundError('Approved canonical reference missing; run setup_dataset.py')
    diff,manifest,pending=inspect_width_dataset(root/'dataset',load_preparation_manifest(root))
    if not diff['exact_matches'] or manifest is None or pending:
        raise ValueError('Golden dataset verification failed; run setup_dataset.py. No source changes made.')
    try:
        cfg,audit,_=latest_prepared(root)
    except (FileNotFoundError,ValueError,KeyError,RuntimeError) as exc:
        raise RuntimeError('Canonical source verification passed, but no compatible finalized ETL exists. Run python scripts/setup_dataset.py --canonical-only --offline first.') from exc
    observed=validate_scientific_audit(cfg,audit,manifest,root)
    return (cfg,observed) if return_scientific_audit else cfg


def split_dataset(root, *, import_lock=None, split_version='v1', allow_new_split=False,
                  solver_time_limit_sec=None, export=True):
    """Verify an existing split or explicitly create a named, immutable variant.

    v1 denotes the historical Phase 10 location. A new version uses the same
    verified ETL and a separate checkpoint/lock/figure directory. No existing
    assignment is overwritten, even when a new solver budget is requested.
    """
    from dataclasses import replace
    from .layout import read_split_lock
    from .pipeline import _verify_checkpoint, load_benchmark
    from .split_exports import export_partitions, validate_split
    root=Path(root).expanduser().resolve()
    cfg=replace(require_finalized_dataset(root),benchmark_version=split_version)
    omission_options={}
    if export:
        from .orientation_enhancements import load_orientation
        from .omitted_observations import load_omissions
        load_orientation(root,cfg)  # require current upstream enhancement before solving
        omission_dir,_,_=load_omissions(root,cfg)
        omission_options={'omissions_manifest_sha256':sha256_file(omission_dir/'manifest.json')}
    folder=cfg.checkpoint(10).parent
    lock=folder/'static_split_lock.json'
    staged=folder/'import_split_lock.json'
    receipt=cfg.checkpoint(10).with_suffix('.receipt.json')
    if solver_time_limit_sec is not None:
        import math
        if not math.isfinite(float(solver_time_limit_sec)) or float(solver_time_limit_sec)<=0:
            raise ValueError("Solver time limit must be finite and positive")
    if import_lock is not None and allow_new_split:
        raise ValueError('Choose prior lock import or fresh solve, not both')
    if lock.is_file() and import_lock is not None:
        if set(read_split_lock(lock)['test_observation_ids'])!=set(read_split_lock(import_lock)['test_observation_ids']):
            raise ValueError('Existing split differs from requested import; use a new version')
    if receipt.is_file():
        meta=_verify_checkpoint(cfg,10)
        frozen=read_split_lock(lock)
        if export and frozen['config'].get('omissions_manifest_sha256')!=omission_options['omissions_manifest_sha256']:
            raise ValueError('Frozen split predates current omission policy; use a fresh version or destructive_cleanup.py')
        if solver_time_limit_sec is not None and float(solver_time_limit_sec)!=float(frozen['config']['solver_time_limit_sec']):
            raise ValueError('Solver budget differs from completed split; use a new split version')
        # A completed historical benchmark is a versioned input artifact, not
        # a request to reexecute the now-updated stage implementation.
        # Verify receipt/parent/lock bytes, readiness, membership and constraints.
        tables=load_benchmark(cfg)
        validate_split(tables,frozen)
        print('Verified existing frozen benchmark:', split_version, flush=True)
    else:
        if split_version=='v1':
            stage_prior_split(root,cfg.output_root,import_lock=import_lock)
        elif import_lock is not None and not lock.exists():
            prior=read_split_lock(import_lock)
            folder.mkdir(parents=True,exist_ok=True)
            if staged.exists():
                if set(read_split_lock(staged)['test_observation_ids'])!=set(prior['test_observation_ids']):
                    raise ValueError('Staged split differs from requested import')
            else:
                with staged.open('xb') as stream:
                    stream.write(Path(import_lock).read_bytes())
        if not lock.exists() and not staged.exists() and not allow_new_split:
            raise ValueError('No frozen split in this version; explicitly use --allow-new-split')
        prior=read_split_lock(lock if lock.exists() else staged) if lock.exists() or staged.exists() else None
        budget=float(solver_time_limit_sec if solver_time_limit_sec is not None else
                     (prior['config']['solver_time_limit_sec'] if prior and lock.exists() else 100.))
        if lock.exists() and budget!=float(prior['config']['solver_time_limit_sec']):
            raise ValueError('Existing split lock uses a different budget; use a new version')
        tables=build_benchmark(cfg,seed=42,test_observations=1212,solver_time_limit_sec=budget,**omission_options)
        validate_split(tables,read_split_lock(lock))
    if export:
        dest=export_partitions(root,cfg,tables)
        print('Versioned TRAIN/TEST inputs:',dest,flush=True)
    return cfg,tables
