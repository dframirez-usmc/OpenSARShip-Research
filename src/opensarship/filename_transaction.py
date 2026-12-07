"""Verified, explicitly approved filename publication; no image/XML rewriting.

Run only with exclusive access to the dataset. A process crash can leave
rename_work/ with originals and plan.json. Never delete it blindly.
"""
from __future__ import annotations
import json
import os
import shutil
from pathlib import Path, PurePosixPath
from collections import Counter
import hashlib
import re
import unicodedata
import pandas as pd
from opensarship.filenames import image_id, path_key, UINT8_FILENAME_PATTERN, ACQUISITION_IMAGE_PATTERN, FORMATTED_LABELS, SPACE_LABELS, SINGLE_POL, VISUAL
from opensarship.runtime import progress
from opensarship.filename_reports import REVIEW_CLASS, REVIEW_CONTENT
from opensarship.acquisition import atomic_json, safe_parts, check_plain, hash_file, path_units


def exact_path(root, relative):
    parts=safe_parts(relative)
    if '/'.join(parts)!=relative: raise ValueError(f'Noncanonical relative path: {relative}')
    p=root
    for component in parts:
        p=p/component
        if p.exists() or p.is_symlink(): check_plain(p)
    return p


def read_audit(report):
    """Validate original v0.4 report or current complete gzip audit.

    Old summary authenticates only the full-width proposal CSV. Compare its
    rows to the full audit, then independently hash every current dataset file.
    """
    report=Path(report).resolve()
    summary=json.loads((report/'filename_summary.json').read_text(encoding='utf-8'))
    if not summary.get('complete') or not summary.get('audit_only') or summary.get('dataset_modified'):
        raise ValueError('Use a successful read-only filename audit')
    path=report/'filename_audit.csv.gz'
    digest=hash_file(path)
    a=pd.read_csv(path,encoding='utf-8-sig',dtype=str,keep_default_na=False)
    if len(a)!=summary['files_inspected'] or a.duplicated(['dataset','original_relative_path']).any():
        raise ValueError('Audit population mismatch')
    proposals=report/'filename_proposals.csv'
    if hash_file(proposals)!=summary['proposal_sha256']: raise ValueError('Proposal checksum mismatch')
    attention=a.original_relative_path.ne(a.proposed_relative_path)|a.status.isin(['review','blocked'])
    if summary.get('audit_sha256'):
        if digest!=summary['audit_sha256']: raise ValueError('Full audit checksum mismatch')
    else:
        p=pd.read_csv(proposals,encoding='utf-8-sig',dtype=str,keep_default_na=False)
        pd.testing.assert_frame_equal(a.loc[attention].reset_index(drop=True),p,check_dtype=True)
    if int(a.original_relative_path.ne(a.proposed_relative_path).sum())!=summary['changed_filename_candidates']:
        raise ValueError('Proposal population mismatch')
    return a,summary,digest


def validate_snapshot(audit, config, snapshot):
    """Verify complete inventory plus every source hash against approved audit."""
    actual,dirs=snapshot(config,check_xml=True)
    expected={(r.dataset,r.original_relative_path):int(r.size_bytes) for r in audit.itertuples(index=False)}
    if len(expected)!=len(audit) or {k:v[0] for k,v in actual.items()}!=expected:
        raise ValueError('Dataset path/size population differs from approved audit')
    roots=config.dataset_paths
    for r in progress(list(audit.itertuples(index=False)),desc='Verify source SHA-256'):
        if (r.original_dataset_relative_path!=roots[r.dataset].name+'/'+r.original_relative_path or
                r.proposed_dataset_relative_path!=roots[r.dataset].name+'/'+r.proposed_relative_path):
            raise ValueError('Audit root mapping differs from dataset')
        p=exact_path(roots[r.dataset],r.original_relative_path)
        if not re.fullmatch(r'[a-f0-9]{64}',r.sha256) or hash_file(p)!=r.sha256:
            raise ValueError(f'Source hash differs from audit: {p}')
    if snapshot(config)!=(actual,dirs): raise ValueError('Dataset changed while validating audit')
    return actual,dirs


def allowed_change(row):
    """Re-derive allowed spelling-only edit from the audited scientific evidence.

    A review flag from image content/class disagreement does not authorize
    semantic reclassification. Unknown flags or reasons block publication.
    """
    if row.status=='blocked': return False
    if set(filter(None,row.review_reasons.split(';')))-{REVIEW_CLASS,REVIEW_CONTENT}: return False
    old=PurePosixPath(row.original_relative_path); new=PurePosixPath(row.proposed_relative_path)
    if old==new: return False
    if old.parent!=new.parent or old.suffix!=new.suffix or old.name!=row.original_filename or new.name!=row.proposed_filename:
        raise ValueError('Proposal changes directory, extension or inconsistent name')
    safe_parts(new.as_posix())
    if row.file_kind=='xml':
        return new.name=='Metadata.xml' and row.reasons=='canonical_acquisition_xml_name' and old.name!='Ship.xml'
    if row.file_kind!='image': return False
    if row.representation=='Standalone_Uint8':
        a=UINT8_FILENAME_PATTERN.fullmatch(old.stem); b=UINT8_FILENAME_PATTERN.fullmatch(new.stem)
        if not a or not b or any(a[f'filename_int_{i}_raw']!=b[f'filename_int_{i}_raw'] for i in range(1,5)): return False
        suffix=a['filename_suffix']; dst=b['filename_suffix']; pol=row.resolved_polarization
        if dst!=pol or dst not in {'VV','VH','HH','HV'}: return False
        if suffix.upper() in {'VV','VH','HH','HV'}: return suffix.upper()==dst and row.reasons=='uppercase_polarization'
        return (bool(re.fullmatch(r'y\d+',suffix,re.I)) and int(suffix[1:])==int(a['filename_int_2_raw']) and
                SINGLE_POL.get(row.polarization_code)==dst and row.polarization_source=='candidate_single_pol_source' and
                row.reasons=='replace_repeated_y_with_verified_single_polarization')
    a=ACQUISITION_IMAGE_PATTERN.fullmatch(old.stem); b=ACQUISITION_IMAGE_PATTERN.fullmatch(new.stem)
    if not a or not b: return False
    for k in ('visual_prefix','center_x','center_y'):
        if a[k]!=b[k]: return False
    label=a['filename_ship_type']; dest_label=label.replace(' ','_') if label in SPACE_LABELS else label
    if b['filename_ship_type']!=dest_label or FORMATTED_LABELS.get(label,label)!=row.filename_class: return False
    expected=a['filename_polarization']
    if row.representation in VISUAL:
        if expected: expected=expected.upper()
        elif SINGLE_POL.get(row.polarization_code)==row.resolved_polarization: expected=row.resolved_polarization
        else: return False
        if expected!=row.resolved_polarization: return False
    elif row.representation not in ('Patch','Patch_Cal') or expected is not None: return False
    return b['filename_polarization']==expected


def make_plan(audit, scope, include_inferred_review, consolidate_readme):
    plan=[]; skipped=[]
    for r in audit.itertuples(index=False):
        jpeg=r.representation=='Standalone_Uint8'
        if r.original_relative_path==r.proposed_relative_path or scope=='documentation': continue
        if scope=='acquisition' and jpeg or scope=='uint8' and not jpeg: continue
        if not allowed_change(r):
            skipped.append(r.original_dataset_relative_path); continue
        if REVIEW_CONTENT in r.review_reasons.split(';') and not include_inferred_review:
            skipped.append(r.original_dataset_relative_path); continue
        plan.append(dict(original=r.original_dataset_relative_path,destination=r.proposed_dataset_relative_path,
                         sha256=r.sha256,size_bytes=int(r.size_bytes),operation='rename',publish=True))
    if consolidate_readme:
        docs=audit.loc[audit.file_kind.eq('documentation') & audit.original_filename.str.casefold().eq('readme.pdf')]
        for ds,g in docs.groupby('dataset',sort=True):
            if len(g)<2: continue
            if g.sha256.nunique()!=1 or g.size_bytes.nunique()!=1:
                raise ValueError(f'Distinct ReadMe contents in {ds}; no consolidation attempted')
            dest=PurePosixPath(g.original_dataset_relative_path.iloc[0]).parts[0]+'/ReadMe.pdf'
            rows=g.sort_values('original_dataset_relative_path')
            # A preexisting canonical root copy is the retained document.
            if dest in set(rows.original_dataset_relative_path):
                rows=rows.loc[rows.original_dataset_relative_path.ne(dest)]
                for r in rows.itertuples(index=False):
                    plan.append(dict(original=r.original_dataset_relative_path,destination=dest,sha256=r.sha256,size_bytes=int(r.size_bytes),operation='readme_duplicate',publish=False))
            else:
                for i,r in enumerate(rows.itertuples(index=False)):
                    plan.append(dict(original=r.original_dataset_relative_path,destination=dest,sha256=r.sha256,size_bytes=int(r.size_bytes),operation='readme_consolidation' if i==0 else 'readme_duplicate',publish=i==0))
    return plan,skipped


def validate_plan(audit,plan,root):
    old={r.original_dataset_relative_path:r for r in audit.itertuples(index=False)}
    changed={r['original'] for r in plan}
    if len(changed)!=len(plan) or not changed<=old.keys(): raise ValueError('Invalid transaction source population')
    final={p:(int(r.size_bytes),r.sha256) for p,r in old.items() if p not in changed}
    fold=lambda p:unicodedata.normalize('NFC',p).casefold()
    folded={fold(p):p for p in final}
    if len(folded)!=len(final): raise ValueError('Case-insensitive source collision')
    for op in plan:
        source=old[op['original']]
        if source.sha256!=op['sha256'] or int(source.size_bytes)!=op['size_bytes']: raise ValueError('Transaction source hash/size mismatch')
        dest=op['destination']; dst=exact_path(root,dest)
        if path_units(dst)>=260: raise ValueError(f'Proposed Windows path too long: {dst}')
        if op['publish']:
            if fold(dest) in folded: raise ValueError(f'Portable destination collision: {dest}')
            folded[fold(dest)]=dest; final[dest]=(op['size_bytes'],op['sha256'])
            # Only an alias of the same case-only source can already exist.
            src=exact_path(root,op['original'])
            if dst.exists() and not (dest.casefold()==op['original'].casefold() and os.path.samefile(src,dst)):
                raise ValueError(f'Destination already exists: {dst}')
        elif final.get(dest)!=(op['size_bytes'],op['sha256']):
            raise ValueError('ReadMe duplicate does not match retained copy')
    return final


def publish_exclusive(source,dest,expected):
    """Link on supported volumes, otherwise exclusive verified copy."""
    created=False
    try:
        try:
            os.link(source,dest); created=True
        except OSError:
            with source.open('rb') as inp, dest.open('xb') as out:
                created=True; shutil.copyfileobj(inp,out); out.flush(); os.fsync(out.fileno())
        if hash_file(dest)!=expected: raise IOError(f'Published checksum mismatch: {dest}')
    except BaseException:
        if created: dest.unlink(missing_ok=True)
        raise


def run_transaction(dataset,work,plan,verify,report,*,commit_hook=None,rollback_hook=None,recovery_metadata=None):
    """Stage every source before publication. Roll back ordinary exceptions.

    `verify` runs while original bytes remain safely staged. The immutable plan
    and recovery journal are outside the dataset. No forced overwrite occurs.
    """
    work.mkdir(exist_ok=False)
    staged=[]; published=[]
    ops=[{**op,'staged':f'{i:07d}.original'} for i,op in enumerate(plan)]
    try:
        atomic_json(work/'plan.json',{'dataset':str(dataset),'operations':ops,'recovery_metadata':recovery_metadata or {}})
        atomic_json(report/'transaction_plan.json',{'dataset':str(dataset),'operations':ops})
        for op in progress(ops,desc='Stage original filenames'):
            src=exact_path(dataset,op['original']); temp=work/op['staged']
            if temp.exists() or hash_file(src)!=op['sha256']: raise IOError('Source changed before staging')
            src.rename(temp); staged.append(op)
        for op in progress(ops,desc='Publish standardized filenames'):
            if not op['publish']: continue
            dst=exact_path(dataset,op['destination'])
            if dst.exists() or dst.is_symlink(): raise FileExistsError(dst)
            publish_exclusive(work/op['staged'],dst,op['sha256']); published.append(op)
        verify()
        if commit_hook is not None: commit_hook()
        atomic_json(work/'verified.json',{'complete':True})
    except BaseException:
        # Only remove targets that this transaction actually created.
        try:
            for op in reversed(published):
                dst=exact_path(dataset,op['destination'])
                if hash_file(dst)!=op['sha256']: raise IOError(f'Published file was modified: {dst}')
                dst.unlink()
            for op in reversed(staged):
                src=exact_path(dataset,op['original']); tmp=work/op['staged']
                if src.exists() or src.is_symlink(): raise FileExistsError(src)
                tmp.rename(src)
            if rollback_hook is not None: rollback_hook()
            shutil.rmtree(work)
            atomic_json(report/'transaction_result.json',{'complete':False,'rolled_back':True})
        except BaseException as rollback:
            atomic_json(report/'transaction_result.json',{'complete':False,'rolled_back':False,'error':str(rollback),'recovery_directory':str(work)})
            raise RuntimeError(f'Rollback incomplete; preserve {work} and transaction_plan.json') from rollback
        raise
    # Successful verification is a commit point. If cleanup fails, keep the
    # verified marker and report success with cleanup pending, not rollback.
    result={'complete':True,'rolled_back':False,'operations':len(ops),'cleanup_pending':False}
    try: shutil.rmtree(work)
    except OSError: result.update(cleanup_pending=True,recovery_directory=str(work))
    atomic_json(report/'transaction_result.json',result)
    return result


def documentation_manifest(plan, prior=None):
    rows=list((prior or {}).get('operations',[]))+[r for r in plan if r['operation'].startswith('readme_')]
    return {'complete':True,'operations':rows,'removed_file_count':sum(not r['publish'] for r in rows)}


def expected_file_count(setup,reports,dataset):
    """Account only for verified, explicitly recorded duplicate ReadMe removals."""
    n=int(setup['counts']['file']); path=reports/'documentation_consolidation.json'
    if not path.exists(): return n
    manifest=json.loads(path.read_text(encoding='utf-8'))
    if not manifest.get('complete'): raise ValueError('Incomplete documentation consolidation')
    ops=manifest['operations']; originals=set(); count=0
    for r in ops:
        orig=exact_path(dataset,r['original']); dest=exact_path(dataset,r['destination'])
        if orig==dest or r['original'] in originals or orig.name.casefold()!='readme.pdf' or dest.name!='ReadMe.pdf' or orig.exists():
            raise ValueError('Documentation consolidation provenance inconsistent')
        originals.add(r['original'])
        if hash_file(dest)!=r['sha256']: raise ValueError('Consolidated documentation checksum mismatch')
        count+=not r['publish']
    if count!=manifest['removed_file_count']: raise ValueError('Documentation removal count mismatch')
    return n-count


def recover_interrupted_transaction(dataset, reports, work):
    """Explicit rollback of an interrupted, not-yet-verified transaction.

    Preconditions: exclusive filesystem access; no outside edits. Validate
    all surviving originals and published targets before removing any target.
    A verified transaction is already committed and must not be rolled back.
    """
    check_plain(work)
    if (work/'verified.json').exists():
        raise RuntimeError('Transaction already verified/committed. Review its results before removing cleanup residue.')
    document=json.loads((work/'plan.json').read_text(encoding='utf-8'))
    if Path(document['dataset']).resolve()!=dataset.resolve(): raise ValueError('Recovery dataset differs from recorded plan')
    ops=document['operations']; recovery=document.get('recovery_metadata',{})
    if recovery.get('reports_dir') and Path(recovery['reports_dir']).resolve()!=reports.resolve():
        raise ValueError('Recovery reports directory differs from recorded plan')
    if len({r['original'] for r in ops})!=len(ops): raise ValueError('Duplicate original recovery paths')
    def exact_exists(path):
        return path.parent.is_dir() and path.name in os.listdir(path.parent)
    staged=[]; published=[]
    for i,op in enumerate(progress(ops,desc='Validate recovery plan')):
        if op['staged']!=f'{i:07d}.original': raise ValueError('Unexpected staged path')
        src=exact_path(dataset,op['original']); tmp=work/op['staged']; dst=exact_path(dataset,op['destination'])
        if not re.fullmatch(r'[a-f0-9]{64}',op['sha256']): raise ValueError('Invalid recovery hash')
        if tmp.exists():
            check_plain(tmp)
            if hash_file(tmp)!=op['sha256']: raise IOError(f'Staged original hash mismatch: {tmp}')
            if exact_exists(src): raise IOError(f'Original and staged copy both exist: {src}; inspect manually')
            staged.append(op)
            if op['publish'] and exact_exists(dst):
                if not dst.is_file() or hash_file(dst)!=op['sha256']: raise IOError(f'Unexpected published content: {dst}')
                published.append(op)
        else:
            if not exact_exists(src) or hash_file(src)!=op['sha256']:
                raise IOError(f'Original not recoverable from recorded paths: {src}')
    # No candidate destinations overlap other original paths, except the
    # same file's case-only alias (which exact_exists distinguishes).
    for op in progress(published,desc='Remove verified published targets'):
        exact_path(dataset,op['destination']).unlink()
    for op in progress(staged,desc='Restore original names'):
        src=exact_path(dataset,op['original'])
        if src.exists() or src.is_symlink(): raise FileExistsError(src)
        (work/op['staged']).rename(src)
    if recovery.get('documentation_manifest_changed'):
        path=reports/'documentation_consolidation.json'
        old=recovery.get('documentation_manifest_previous')
        if old is None: path.unlink(missing_ok=True)
        else: atomic_json(path,old)
    atomic_json(reports/'filename_recovery_result.json',{'complete':True,'rolled_back':True,'restored':len(staged),'operations':len(ops)})
    shutil.rmtree(work)
