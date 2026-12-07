#!/usr/bin/env python3
"""Metadata-backed filename audit and explicitly approved rename transaction.

Default is read-only. --from-audit reuses a verified snapshot without rerunning
ETL. --apply requires the complete audit and its SHA-256 approval. All selected
renames are verified by a fresh ETL before the transaction is committed.
"""
from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET

import pandas as pd
from opensarship import RunConfig, run_etl, load_tables
from opensarship.filenames import plan_filenames, image_id
from opensarship.pipeline import sha256_file
from opensarship.filename_reports import write_proposal_reports, render_jpeg_review
from opensarship.runtime import progress
from opensarship.validation import REFERENCE_PROFILES
from opensarship.acquisition import check_plain, walk_sorted, safe_parts, atomic_json, log, path_units
from opensarship.filename_transaction import (read_audit, validate_snapshot, make_plan, validate_plan, run_transaction,
                                  documentation_manifest, expected_file_count, recover_interrupted_transaction)

IMAGE_EXT = {'.tif', '.tiff', '.png', '.jpg', '.jpeg'}
FORMAT_EXT = {'TIFF': {'.tif','.tiff'}, 'PNG': {'.png'}, 'JPEG': {'.jpg','.jpeg'}}


def snapshot(config, *, check_xml=False):
    """Record actual paths and file stat metadata without changing the data."""
    files, dirs = {}, set()
    def fail(exc): raise exc
    if config.canonical_inventory:
        from .preparation import load_preparation_manifest
        manifest = load_preparation_manifest(config.code_root)
    for ds, root in config.dataset_paths.items():
        check_plain(root)
        if config.canonical_inventory:
            from opensarship.source_inventory import canonical_walk
            entries = canonical_walk(config, ds, manifest=manifest)
        else:
            entries = walk_sorted(root, fail)
        for folder, subdirs, names in entries:
            for name in subdirs + names:
                path = folder / name; check_plain(path)
                rel = path.relative_to(root).as_posix()
                if name in subdirs:
                    dirs.add((ds, rel)); continue
                if not path.is_file(): raise ValueError(f'Nonregular source: {path}')
                ext = path.suffix.lower()
                if ext not in IMAGE_EXT | {'.xml','.pdf'}:
                    raise ValueError(f'Unexpected file type: {path}')
                st = path.stat(); files[(ds,rel)] = (st.st_size, st.st_mtime_ns)
                if check_xml and ext == '.xml':
                    raw = path.read_bytes()
                    if b'<!DOCTYPE' in raw.upper().replace(b'\x00',b'') or b'<!ENTITY' in raw.upper().replace(b'\x00',b''):
                        raise ValueError(f'XML declaration requires review: {path}')
                    try: ET.fromstring(raw)
                    except (ET.ParseError, UnicodeError, ValueError, LookupError) as exc:
                        raise ValueError(f'XML not strictly parseable: {path}; run bugfix_opensarship_files.py first') from exc
    return files,dirs


def validate_inventory(frame, initial):
    observed = {(r.dataset,r.relative_path):int(r.size_bytes) for r in frame.itertuples(index=False)}
    if len(observed)!=len(frame) or observed!={k:v[0] for k,v in initial.items()}:
        raise ValueError('ETL inventory does not match the source snapshot')


def verify_binary_formats(images, characteristics):
    if characteristics.image_id.duplicated().any() or set(characteristics.image_id)!=set(images.image_id):
        raise ValueError('Image characterization coverage differs from compiled images')
    if not characteristics.decode_status.eq('ok').all() or not characteristics.source_hash_status.eq('match').all():
        raise ValueError('Image decoding or hash verification failed')
    fmts = characteristics.set_index('image_id').image_format
    for r in images.itertuples(index=False):
        if Path(r.filename).suffix.lower() not in FORMAT_EXT.get(fmts[r.image_id],set()):
            raise ValueError(f'Image binary/extension mismatch: {r.relative_path}; run bugfix script first')


def make_audit(cfg,initial,dirs,*,resume=False):
    tables=run_etl(cfg,resume=resume)
    im=tables['df_compiled_images']; obs=tables['df_compiled']
    inv=load_tables(cfg,2,['df_files'])['df_files']; validate_inventory(inv,initial)
    xml=load_tables(cfg,3,['df_xml_parse_audit','df_documentation_hashes'])
    char=load_tables(cfg,8,['df_image_characteristics'])['df_image_characteristics']
    verify_binary_formats(im,char)
    ic=['dataset','relative_path','filename','file_sha256','file_status','image_id','source_image_id',
        'observation_id','xml_record_id','scene_id','image_representation','resolved_polarization',
        'resolved_polarization_source','polarization_code','source_image_link_status','content_status',
        'filename_ship_type',*['filename_int_'+str(i) for i in range(1,5)]]
    oc=['observation_id','xml_record_id','scene_id','center_x','center_y','patch_filename_ship_type',
        'ais_ship_type_group','mt_elaborated_type','sar_manual_length_m','ais_length_m','ais_width_m',
        'mt_length_overall_m','mt_breadth_extreme_m']
    audit=plan_filenames(inv[['dataset','relative_path','filename','size_bytes']],im[ic],obs[oc],
                        xml['df_xml_parse_audit'][['dataset','relative_path','source_sha256','scene_id','parse_status','xml_role']],
                        xml['df_documentation_hashes'][['dataset','relative_path','sha256']],dirs)
    roots={k:v.name for k,v in cfg.dataset_paths.items()}
    audit['original_dataset_relative_path']=[roots[d]+'/'+r for d,r in zip(audit.dataset,audit.original_relative_path)]
    audit['proposed_dataset_relative_path']=[roots[d]+'/'+r for d,r in zip(audit.dataset,audit.proposed_relative_path)]
    audit['metadata_link_status']=audit.original_image_id.map(im.set_index('image_id').source_image_link_status)
    native=char.set_index('image_id')
    for col in ('image_format','image_width_px','image_height_px','image_channel_count','native_dtype'):
        audit[col]=audit.original_image_id.map(native[col])
    audit['proposed_absolute_path_utf16_units']=[path_units(cfg.dataset_paths[d]/r) for d,r in zip(audit.dataset,audit.proposed_relative_path)]
    long=audit.proposed_absolute_path_utf16_units.ge(260)
    audit.loc[long & audit.status.ne('blocked'),'status']='review'
    audit.loc[long,'review_reasons']=audit.loc[long,'review_reasons'].map(lambda s:';'.join(filter(None,[s,'legacy_windows_path_length'])))
    if snapshot(cfg)!=(initial,dirs): raise RuntimeError('Dataset changed during audit; do not use proposed paths')
    info={'reference_profile':cfg.reference_profile,'images':len(im),'observations':len(obs),'xml_files':len(xml['df_xml_parse_audit']),
          'dataset_paths':{k:str(v) for k,v in cfg.dataset_paths.items()},'etl_output_root':str(cfg.output_root),
          'etl_checkpoint_sha256':{str(i):sha256_file(cfg.checkpoint(i)) for i in range(2,10)}}
    return audit,info


def save_reports(audit,out,info):
    audit=write_proposal_reports(audit,out)
    changed=audit.original_relative_path.ne(audit.proposed_relative_path)
    class_review=audit.loc[audit.review_reasons.str.contains('cross_representation_class_variation',regex=False),
        ['observation_id','scene_id','xml_record_id','observed_class_variants','patch_class','ais_class','mt_class']].drop_duplicates('observation_id')
    class_review.to_csv(out/'class_variation_review.csv',index=False,encoding='utf-8-sig')
    reasons=Counter(r for row in audit.reasons for r in row.split(';') if r)
    reviews=Counter(r for row in audit.review_reasons for r in row.split(';') if r)
    summary={**info,'complete':True,'audit_only':True,'dataset_modified':False,'files_inspected':len(audit),
             'changed_filename_candidates':int(changed.sum()),'status_counts':{k:int(v) for k,v in audit.status.value_counts().items()},
             'reason_counts':dict(reasons),'review_reason_counts':dict(reviews),'class_variation_observations':len(class_review),
             'proposal_sha256':sha256_file(out/'filename_proposals.csv'),'audit_sha256':sha256_file(out/'filename_audit.csv.gz'),
             'note':'Full gzip audit is authoritative. Proposed IDs are hypothetical until a verified transaction commits.'}
    atomic_json(out/'filename_summary.json',summary)
    log(f'Files inspected: {len(audit):,}; filename change candidates: {int(changed.sum()):,}')
    log(f'Status: {summary["status_counts"]}; reports: {out}')
    log(f'Full audit approval SHA-256: {summary["audit_sha256"]}')
    return audit,summary


def verify_post_mapping(before, after, plan, expected, mapping_path=None):
    """Check every path/hash plus stable scientific keys, using actual new IDs."""
    observed={r.original_dataset_relative_path:(int(r.size_bytes),r.sha256) for r in after.itertuples(index=False)}
    if len(observed)!=len(after) or observed!=expected: raise ValueError('Post-rename file/hash population differs')
    renames={op['original']:op['destination'] for op in plan if op['operation']=='rename'}
    rows=before.loc[before.file_kind.eq('image')].reset_index(drop=True)
    dest=rows.original_dataset_relative_path.map(renames).fillna(rows.original_dataset_relative_path)
    new=after.set_index('original_dataset_relative_path',verify_integrity=True).loc[dest].reset_index(drop=True)
    for col in ('observation_id','xml_record_id','scene_id','representation','resolved_polarization','filename_class','content_status','patch_class','ais_class','mt_class','observed_class_variants','polarization_code'):
        if not rows[col].fillna('').astype(str).eq(new[col].fillna('').astype(str)).all():
            bad=rows.loc[~rows[col].fillna('').astype(str).eq(new[col].fillna('').astype(str)), 'original_dataset_relative_path'].iloc[0]
            raise ValueError(f'Post-rename association mismatch ({col}): {bad}')
    for col in ('center_x','center_y','sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m'):
        a,b=(pd.to_numeric(frame[col],errors='coerce') for frame in (rows,new))
        if not (a.eq(b)|(a.isna()&b.isna())).all(): raise ValueError(f'Post-rename metadata mismatch ({col})')
    if new.original_image_id.duplicated().any(): raise ValueError('Duplicate new image IDs')
    for r in progress(new.itertuples(index=False),total=len(new),desc='Verify post-rename image IDs'):
        if r.original_image_id!=image_id(r.dataset,r.original_relative_path): raise ValueError('New image ID mismatch')
    ids=dict(zip(rows.original_image_id,new.original_image_id))
    if len(ids)!=len(rows) or not rows.original_source_image_id.map(ids).eq(new.original_source_image_id).all():
        raise ValueError('Post-rename source image association mismatch')
    if mapping_path is not None:
        mapping=pd.DataFrame({'original_dataset_relative_path':rows.original_dataset_relative_path,'actual_dataset_relative_path':dest,
            'original_image_id':rows.original_image_id,'actual_image_id':new.original_image_id,
            'original_source_image_id':rows.original_source_image_id,'actual_source_image_id':new.original_source_image_id,
            'observation_id':rows.observation_id,'xml_record_id':rows.xml_record_id,'sha256':rows.sha256,
            'resolved_polarization':rows.resolved_polarization,'original_polarization_source':rows.polarization_source,
            'actual_polarization_source':new.polarization_source,'original_content_status':rows.content_status})
        mapping.to_csv(mapping_path,index=False,encoding='utf-8-sig',compression='gzip')
    return {'images_verified':len(rows),'observation_ids_verified':int(rows.observation_id.nunique()),'files_verified':len(after)}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--dataset-dir',default='dataset'); p.add_argument('--reports-dir',default='reports')
    mode=p.add_mutually_exclusive_group(); mode.add_argument('--audit-only',action='store_true'); mode.add_argument('--apply',action='store_true'); mode.add_argument('--recover-rollback',action='store_true',help='Restore original paths after an interrupted uncommitted transaction')
    p.add_argument('--reference-policy',choices=['warn','strict','off'],default='warn')
    p.add_argument('--reference-profile',choices=REFERENCE_PROFILES,default='repaired',help='Reference for input ETL; use standardized_consolidated for a fully standardized dataset with consolidated README')
    p.add_argument('--from-audit',type=Path,help='Successful audit report directory (v0.4 or later); verify current source bytes and reuse report')
    p.add_argument('--reuse-etl',action='store_true',help='With --from-audit, also reuse same-code validated ETL checkpoints; incompatible checkpoints fail')
    p.add_argument('--review-jpegs',action='store_true',help='Render local side-by-side PNG sheets for flagged cohorts')
    p.add_argument('--scope',choices=['all','acquisition','uint8','documentation'],default='all')
    p.add_argument('--approve-sha256',help='Explicit SHA-256 of full filename_audit.csv.gz; required to apply')
    p.add_argument('--include-inferred-review',action='store_true',help='Also approve metadata-supported inferred suffixes flagged for image-content review')
    p.add_argument('--consolidate-readme',action='store_true',help='With --apply, consolidate identical per-source ReadMe PDFs into one root-level copy')
    args=p.parse_args(argv)
    if args.apply and (not args.from_audit or not args.approve_sha256): p.error('--apply requires --from-audit and --approve-sha256')
    if args.reuse_etl and (not args.from_audit or args.apply): p.error('--reuse-etl requires --from-audit and read-only mode')
    if not args.apply and (args.consolidate_readme or args.include_inferred_review or args.approve_sha256): p.error('Approval options require --apply')
    if args.scope=='documentation' and args.apply and not args.consolidate_readme: p.error('Documentation scope requires --consolidate-readme')
    for value in (args.dataset_dir,args.reports_dir):
        if len(safe_parts(value))!=1: p.error('Expected one directory name beneath root')
    if args.dataset_dir.casefold() in {args.reports_dir.casefold(),'outputs','scripts','src','downloads','rename_work','fix_work','setup_work'} or args.reports_dir.casefold() in {'outputs','scripts','src','downloads','rename_work','fix_work','setup_work'}:
        p.error('Dataset and reports must be separate from code and work directories')
    root=args.root.expanduser().resolve(); dataset=root/args.dataset_dir; reports=root/args.reports_dir
    check_plain(dataset); reports.mkdir(exist_ok=True); check_plain(reports)
    if args.recover_rollback:
        if args.from_audit or args.review_jpegs or args.reuse_etl: p.error('Recovery is a separate operation')
        if any((root/name).exists() for name in ('fix_work','setup_work','prepare_work')): raise RuntimeError('Another dataset operation may be active')
        recover_interrupted_transaction(dataset,reports,root/'rename_work')
        log('Interrupted transaction rolled back. Original filenames restored.')
        return 0
    for name in ('rename_work','fix_work','setup_work','prepare_work'):
        if (root/name).exists(): raise RuntimeError(f'Existing {name}; ensure no concurrent operation or unfinished recovery')
    report_root=reports/'filename_standardization'; report_root.mkdir(parents=True,exist_ok=True); check_plain(report_root)
    out=Path(tempfile.mkdtemp(prefix='run-',dir=report_root))
    output_parent=root/'outputs'/'filename_audit'; output_parent.mkdir(parents=True,exist_ok=True); check_plain(output_parent)
    def fresh_config(profile=None):
        return RunConfig(dataset,output_parent/out.name,code_root=root,
                         reference_policy=args.reference_policy,reference_profile=profile or args.reference_profile,
                         export_csv=False,color_logs=True,
                         canonical_inventory=(not args.apply and (profile or args.reference_profile)=='standardized_consolidated'
                                              and (root/'docs/reference_snapshots/preparation_manifest.csv.gz').is_file()))
    cfg=fresh_config(); cfg.verify_sources()
    if not cfg.canonical_inventory and {x.resolve() for x in dataset.iterdir()}!=set(cfg.dataset_paths.values()):
        raise ValueError('Filename audit requires exactly the three default source distributions')
    try:
        log('Step 1 of 3: Validate source snapshot and strict XML parsing')
        if cfg.canonical_inventory:
            from .preparation import load_preparation_manifest, require_dataset
            validation=require_dataset(dataset,load_preparation_manifest(root).after,allow_extras=True)
            atomic_json(out/'canonical_dataset_validation.json',validation)
        initial,dirs=snapshot(cfg,check_xml=True)
        setup_path=reports/'dataset_inventory_summary.json'
        if not cfg.canonical_inventory and setup_path.is_file():
            baseline=json.loads(setup_path.read_text(encoding='utf-8'))
            if not baseline.get('complete') or expected_file_count(baseline,reports,dataset)!=len(initial):
                raise ValueError('Dataset differs from successful setup population')
        log(f'Files before ETL: {len(initial):,}')
        if args.from_audit:
            audit,info,digest=read_audit(args.from_audit)
            initial,dirs=validate_snapshot(audit,cfg,snapshot)
            info={**info,'reused_audit':str(args.from_audit.resolve()),'reused_audit_sha256':digest}
            log('Step 2 of 3: Reuse metadata-backed audit after verifying all source bytes')
            if args.reuse_etl:
                cfg=RunConfig.from_output(info['etl_output_root'])
                if cfg.dataset_paths!=fresh_config().dataset_paths: raise ValueError('Checkpoint source roots differ')
                for i in range(2,10):
                    if sha256_file(cfg.checkpoint(i))!=info['etl_checkpoint_sha256'][str(i)]: raise ValueError('Checkpoint checksum mismatch')
                audit,info=make_audit(cfg,initial,dirs,resume=True)
            if args.apply:
                if digest.lower()!=args.approve_sha256.lower(): raise ValueError('Approved audit SHA-256 does not match')
                if args.review_jpegs: render_jpeg_review(audit,dataset,out/'jpeg_review')
                plan,skipped=make_plan(audit,args.scope,args.include_inferred_review,args.consolidate_readme)
                expected=validate_plan(audit,plan,dataset)
                atomic_json(out/'deferred_changes.json',{'paths':skipped})
                log(f'Step 3 of 3: Apply {len(plan):,} approved operations; defer {len(skipped):,} candidates')
                if not plan:
                    atomic_json(out/'transaction_result.json',{'complete':True,'operations':0,'deferred':len(skipped)})
                    return 2 if skipped else 0
                post_info={}
                def verify():
                    new_initial,new_dirs=snapshot(cfg,check_xml=True)
                    # Full approved transaction has a known planned target layout.
                    profile=args.reference_profile
                    if args.scope=='all' and not skipped:
                        consolidated=args.consolidate_readme or profile=='standardized_consolidated'
                        profile='standardized_consolidated' if consolidated else 'standardized'
                    new_cfg=fresh_config(profile)
                    post_audit,details=make_audit(new_cfg,new_initial,new_dirs)
                    # Fill missing scalar values exactly as the on-disk CSV representation does.
                    post_audit=post_audit.astype(object).where(pd.notna(post_audit),'')
                    checks=verify_post_mapping(audit,post_audit,plan,expected,out/'applied_image_mapping.csv.gz')
                    post=out/'post_rename_audit'; post.mkdir()
                    save_reports(post_audit,post,details)
                    post_info.update(checks,etl_output_root=str(new_cfg.output_root))
                # Publish documentation provenance inside the verified transaction;
                docfile=reports/'documentation_consolidation.json'
                old=json.loads(docfile.read_text(encoding='utf-8')) if docfile.exists() else None
                manifest=documentation_manifest(plan,old)
                atomic_json(out/'documentation_consolidation_plan.json',manifest)
                doc_changed=manifest['operations']!=((old or {}).get('operations',[]))
                def commit_docs():
                    if doc_changed: atomic_json(docfile,manifest)
                def restore_docs():
                    if doc_changed:
                        if old is None: docfile.unlink(missing_ok=True)
                        else: atomic_json(docfile,old)
                result=run_transaction(dataset,root/'rename_work',plan,verify,out,commit_hook=commit_docs,rollback_hook=restore_docs,
                    recovery_metadata={'reports_dir':str(reports),'documentation_manifest_changed':doc_changed,'documentation_manifest_previous':old})
                atomic_json(out/'transaction_summary.json',{**result,**post_info,'approved_audit_sha256':digest,'scope':args.scope,'deferred':len(skipped),'documentation_removed':sum(not r['publish'] for r in plan)})
                log(f'Committed transaction. Reports: {out}')
                return 2 if skipped else 0
        else:
            log('Step 2 of 3: Run complete research ETL in a fresh output root')
            audit,info=make_audit(cfg,initial,dirs)
        log('Step 3 of 3: Write and cross-check filename proposals (no dataset changes)')
        audit,summary=save_reports(audit,out,info)
        if args.review_jpegs: render_jpeg_review(audit,dataset,out/'jpeg_review')
        log('Audit complete; dataset unchanged. No renames have been applied.')
        return 2 if audit.status.isin(['review','blocked']).any() else 0
    except BaseException as exc:
        # Never erase transaction outcome or a completed source audit.
        atomic_json(out/'failure.json',{'complete':False,'error':str(exc),'etl_output_root':str(cfg.output_root)})
        raise


if __name__=='__main__': sys.exit(main())
