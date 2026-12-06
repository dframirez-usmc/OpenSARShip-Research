#!/usr/bin/env python3
"""Run fresh ETL and produce a complete, metadata-backed filename audit.

This first release is intentionally audit-only. No filename is modified.
Run the structural bugfix script first and retain the resulting reports.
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
from opensarship.filenames import plan_filenames
from opensarship.pipeline import sha256_file
from setup_opensarship_data import check_plain, walk_sorted, safe_parts, atomic_json, log

IMAGE_EXT = {'.tif', '.tiff', '.png', '.jpg', '.jpeg'}
FORMAT_EXT = {'TIFF': {'.tif','.tiff'}, 'PNG': {'.png'}, 'JPEG': {'.jpg','.jpeg'}}


def snapshot(config, *, check_xml=False):
    """Record actual paths and file stat metadata without changing the data."""
    files, dirs = {}, set()
    def fail(exc): raise exc
    for ds, root in config.dataset_paths.items():
        check_plain(root)
        for folder, subdirs, names in walk_sorted(root, fail):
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


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--dataset-dir',default='dataset')
    p.add_argument('--reports-dir',default='reports')
    p.add_argument('--audit-only',action='store_true',help='Explicitly select the default read-only behavior')
    p.add_argument('--reference-policy',choices=['warn','strict','off'],default='warn')
    args=p.parse_args(argv)
    for value in (args.dataset_dir,args.reports_dir):
        if len(safe_parts(value))!=1: p.error('Expected one directory name beneath root')
    if args.dataset_dir.casefold() in {args.reports_dir.casefold(),'outputs','scripts','src','downloads'}:
        p.error('Dataset must be separate from reports and code/output directories')
    if args.reports_dir.casefold() in {'outputs','scripts','src','downloads'}:
        p.error('Reports must be separate from code/output directories')
    root=args.root.expanduser().resolve()
    dataset=root/args.dataset_dir; reports=root/args.reports_dir
    check_plain(dataset)
    reports.mkdir(exist_ok=True); check_plain(reports)
    report_root=reports/'filename_standardization'; report_root.mkdir(parents=True,exist_ok=True); check_plain(report_root)
    out=Path(tempfile.mkdtemp(prefix='run-',dir=report_root))
    outputs=root/'outputs'; outputs.mkdir(exist_ok=True); check_plain(outputs)
    output_parent=outputs/'filename_audit'
    output_parent.mkdir(exist_ok=True); check_plain(output_parent)
    etl_root=Path(tempfile.mkdtemp(prefix=out.name+'-',dir=output_parent))
    try:
        cfg=RunConfig(dataset,etl_root,code_root=root,reference_policy=args.reference_policy,
                      export_csv=False, color_logs=True)
        cfg.verify_sources()
        if {x.resolve() for x in dataset.iterdir()} != set(cfg.dataset_paths.values()):
            raise ValueError('Filename audit requires exactly the three default source distributions; do not include the redundant original ZIP distribution')
        log('Step 1 of 3: Validate source snapshot and strict XML parsing')
        initial,dirs=snapshot(cfg,check_xml=True)
        setup_path=reports/'dataset_inventory_summary.json'
        if setup_path.is_file():
            baseline=json.loads(setup_path.read_text(encoding='utf-8'))
            if not baseline.get('complete') or baseline['counts']['file']!=len(initial):
                raise ValueError('Dataset differs from successful setup population')
        log(f'Files before ETL: {len(initial):,}')
        log('Step 2 of 3: Run complete research ETL (phases 2–9) in a fresh output root')
        # No cached or frozen benchmark is modified or reused.
        tables=run_etl(cfg,resume=False)
        im=tables['df_compiled_images']; obs=tables['df_compiled']
        inv=load_tables(cfg,2,['df_files'])['df_files']; validate_inventory(inv,initial)
        xml=load_tables(cfg,3,['df_xml_parse_audit','df_documentation_hashes'])
        char=load_tables(cfg,8,['df_image_characteristics'])['df_image_characteristics']
        verify_binary_formats(im,char)
        log('Step 3 of 3: Propose and cross-check filenames (no dataset changes)')
        # Keep only the columns the planner consumes, to reduce peak memory.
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
        # Include the physical root spelling and independent image characterization
        # evidence alongside the logical dataset key used by research checkpoints.
        roots={k:v.name for k,v in cfg.dataset_paths.items()}
        audit['original_dataset_relative_path']=[roots[d]+'/'+r for d,r in zip(audit.dataset,audit.original_relative_path)]
        audit['proposed_dataset_relative_path']=[roots[d]+'/'+r for d,r in zip(audit.dataset,audit.proposed_relative_path)]
        native=char.set_index('image_id')
        for col in ('image_format','image_width_px','image_height_px','image_channel_count','native_dtype'):
            audit[col]=audit.original_image_id.map(native[col])
        # Warn rather than silently approve a proposed path beyond legacy MAX_PATH.
        lengths=[len(str(cfg.dataset_paths[d]/r).encode('utf-16-le'))//2 for d,r in zip(audit.dataset,audit.proposed_relative_path)]
        audit['proposed_absolute_path_utf16_units']=lengths
        long=audit.proposed_absolute_path_utf16_units.ge(260)
        audit.loc[long & audit.status.ne('blocked'),'status']='review'
        audit.loc[long,'review_reasons']=audit.loc[long,'review_reasons'].map(lambda s:';'.join(filter(None,[s,'legacy_windows_path_length'])))
        # Ensure both paths and stat information remain unchanged. Independent
        # ETL phase 8 also rereads and hashes every image against phase 6.
        final,final_dirs=snapshot(cfg)
        if final!=initial or final_dirs!=dirs:
            raise RuntimeError('Dataset changed during audit; do not use proposed paths')
        changed=audit.original_relative_path.ne(audit.proposed_relative_path)
        attention=changed | audit.status.isin(['review','blocked'])
        audit.to_csv(out/'filename_audit.csv.gz',index=False,encoding='utf-8-sig',compression='gzip')
        audit.loc[attention].to_csv(out/'filename_proposals.csv',index=False,encoding='utf-8-sig')
        # One row per observation with class variation; never choose a taxonomy.
        class_review=audit.loc[audit.review_reasons.str.contains('cross_representation_class_variation',regex=False),
            ['observation_id','scene_id','xml_record_id','observed_class_variants','patch_class','ais_class','mt_class']].drop_duplicates('observation_id')
        class_review.to_csv(out/'class_variation_review.csv',index=False,encoding='utf-8-sig')
        reasons=Counter(r for row in audit.reasons for r in row.split(';') if r)
        reviews=Counter(r for row in audit.review_reasons for r in row.split(';') if r)
        summary={'complete':True,'audit_only':True,'dataset_modified':False,'files_inspected':len(audit),
                 'images':len(im),'observations':len(obs),'xml_files':len(xml['df_xml_parse_audit']),
                 'changed_filename_candidates':int(changed.sum()),'status_counts':{k:int(v) for k,v in audit.status.value_counts().items()},
                 'reason_counts':dict(reasons),'review_reason_counts':dict(reviews),
                 'class_variation_observations':len(class_review),
                 'dataset_paths':{k:str(v) for k,v in cfg.dataset_paths.items()},'etl_output_root':str(etl_root),
                 'etl_checkpoint_sha256':{str(i):sha256_file(cfg.checkpoint(i)) for i in range(2,10)},
                 'proposal_sha256':sha256_file(out/'filename_proposals.csv'),
                 'note':'No rename application is implemented. New IDs are hypothetical; review before any future apply step.'}
        atomic_json(out/'filename_summary.json',summary)
        log(f'Files inspected: {len(audit):,}; filename change candidates: {int(changed.sum()):,}')
        log(f'Status: {summary["status_counts"]}; reports: {out}')
        log('Audit complete; dataset unchanged. No renames have been applied.')
        return 2 if audit.status.isin(['review','blocked']).any() else 0
    except BaseException as exc:
        atomic_json(out/'filename_summary.json',{'complete':False,'audit_only':True,'error':str(exc),'etl_output_root':str(etl_root)})
        raise


if __name__=='__main__':
    sys.exit(main())
