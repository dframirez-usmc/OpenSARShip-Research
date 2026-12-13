#!/usr/bin/env python3
"""Capture/compare a reviewed standardized dataset snapshot without re-decoding imagery.

Use a completed filename audit and its verified ETL checkpoints. A reference is
an explicit reviewed Git artifact; comparison never modifies the reference.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys
import pandas as pd
from opensarship.filename_transaction import read_audit
from opensarship.pipeline import RunConfig, load_tables, sha256_file
from opensarship.image_eligibility import image_eligibility

SCHEMA='opensarship-standardized-reference-v1'
FILE_COLUMNS=['dataset','original_relative_path','size_bytes','sha256','file_kind']
LINK_COLUMNS=['dataset','original_relative_path','original_image_id','original_source_image_id',
              'observation_id','xml_record_id','scene_id','representation','resolved_polarization',
              'polarization_source','polarization_code','content_status','filename_class','patch_class',
              'ais_class','mt_class','observed_class_variants','center_x','center_y',
              'sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_width_extreme_m',
              'jpeg_integer_1','jpeg_integer_2','jpeg_integer_3','jpeg_integer_4']
GROUP_COLUMNS=['observation_id','scene_id','xml_record_id','data_take_group_id','canonical_observation_id',
               'vessel_candidate_group_id','split_group_acquisition_id','split_group_vessel_id','split_group_id']


def digest_rows(frame, columns, key):
    """Portable, sorted, explicit-column digest; no absolute paths or gzip timestamps."""
    data=frame[columns].astype('string').fillna('')
    if data.duplicated(key).any(): raise ValueError(f'Duplicate reference key: {key}')
    digest=hashlib.sha256()
    for record in [columns]:
        digest.update((json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
    for row in data.sort_values(key,kind='stable').itertuples(index=False,name=None):
        digest.update((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
    return {'rows':len(data),'columns':columns,'sha256':digest.hexdigest()}


def expected_counts(profile):
    return {'files':119660 if profile=='standardized_consolidated' else 119700,'images':119485,'observations':15697,
            'xml_files':174,'readme_files':1 if profile=='standardized_consolidated' else 41,
            'source_images':92806,'standalone_jpegs':26679,'eligible_images':119479,'excluded_images':6,
            'eligible_observations':15697,'shape_mismatch_jpegs':3,'shape_mismatch_excluded':0,
            'data_take_groups':57,'canonical_candidate_groups':12731,'vessel_candidate_groups':8734,
            'strict_split_groups':1,'native_decode_ok':119485,'verified_source_hashes':119485}


def snapshot_manifest(audit, observations, images, characteristics, *, profile, strict_counts=True):
    if profile not in ('standardized','standardized_consolidated'):
        raise ValueError('Capture only a completed standardized layout')
    if not audit.original_relative_path.eq(audit.proposed_relative_path).all() or audit.status.eq('blocked').any():
        raise ValueError('Reference requires zero pending filename changes and zero blocked rows')
    if not audit.sha256.str.fullmatch(r'[0-9a-f]{64}').all(): raise ValueError('Missing file digest')
    if not audit.size_bytes.str.fullmatch(r'\d+').all(): raise ValueError('Invalid size')
    a=audit.loc[audit.file_kind.eq('image')].copy()
    if not a.original_image_id.is_unique: raise ValueError('Duplicate image IDs')
    if set(a.original_image_id)!=set(images.image_id) or len(images)!=len(a): raise ValueError('Image checkpoint coverage mismatch')
    if set(a.observation_id)!=set(observations.observation_id) or not observations.observation_id.is_unique:
        raise ValueError('Observation checkpoint coverage mismatch')
    merged=a.merge(images[['image_id','source_image_id','file_sha256','observation_id','xml_record_id','resolved_polarization','content_status']],left_on='original_image_id',right_on='image_id',suffixes=('','_checkpoint'),validate='one_to_one')
    for left,right in [('original_source_image_id','source_image_id'),('sha256','file_sha256'),('observation_id','observation_id_checkpoint'),('xml_record_id','xml_record_id_checkpoint'),('resolved_polarization','resolved_polarization_checkpoint'),('content_status','content_status_checkpoint')]:
        if not merged[left].astype('string').fillna('').eq(merged[right].astype('string').fillna('')).all():
            raise ValueError(f'Audit and compiled checkpoint disagree: {left}')
    eligibility=image_eligibility(images,characteristics)
    er=eligibility.merge(images[['image_id','observation_id','content_status']],on='image_id',validate='one_to_one')
    counts={'files':len(audit),'images':len(a),'observations':len(observations),
            'xml_files':int(audit.file_kind.eq('xml').sum()),'readme_files':int(audit.file_kind.eq('documentation').sum()),
            'source_images':int(a.representation.ne('Standalone_Uint8').sum()),'standalone_jpegs':int(a.representation.eq('Standalone_Uint8').sum()),
            'eligible_images':int((~er.flag_research_excluded).sum()),
            'excluded_images':int(er.flag_research_excluded.sum()),
            'eligible_observations':int(er.loc[~er.flag_research_excluded,'observation_id'].nunique()),
            'shape_mismatch_jpegs':int(a.content_status.eq('shape_mismatch_review').sum()),
            'shape_mismatch_excluded':int((er.content_status.eq('shape_mismatch_review')&er.flag_research_excluded).sum()),
            'data_take_groups':int(observations.data_take_group_id.nunique()),
            'canonical_candidate_groups':int(observations.canonical_observation_id.nunique()),
            'vessel_candidate_groups':int(observations.vessel_candidate_group_id.nunique()),
            'strict_split_groups':int(observations.split_group_id.nunique()),
            'native_decode_ok':int(characteristics.decode_status.eq('ok').sum()),
            'verified_source_hashes':int(characteristics.source_hash_status.eq('match').sum())}
    expected=expected_counts(profile)
    # An observation is catalog-eligible if ANY representation is eligible.
    # The single-pixel SAR observation has two larger Patch_RGB renderings;
    # benchmark eligibility separately rejects that observation's native Patch.
    if strict_counts and counts!=expected:
        differences={k:{'expected':expected.get(k),'observed':counts.get(k)} for k in sorted(set(counts)|set(expected)) if counts.get(k)!=expected.get(k)}
        raise ValueError(f'Reference population differs from approved expected counts: {differences}')
    # These are scientific equivalence checks, separate from serialized checkpoint hashes.
    return {'schema':SCHEMA,'reference_profile':profile,'counts':counts,
            'file_inventory':digest_rows(audit,FILE_COLUMNS,['dataset','original_relative_path']),
            'image_associations':digest_rows(a,LINK_COLUMNS,['dataset','original_relative_path']),
            'observation_groups':digest_rows(observations,GROUP_COLUMNS,['observation_id']),
            'research_eligibility':digest_rows(eligibility,['image_id','flag_research_excluded','research_exclusion_reason','alternate_source_image_id','flag_shape_mismatch_no_valid_alternate'],['image_id'])}


def compare_reference(reference,current):
    keys=['schema','reference_profile','counts','file_inventory','image_associations','observation_groups','research_eligibility']
    return [k for k in keys if k not in reference or reference[k]!=current[k]]


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    src=p.add_mutually_exclusive_group(required=True)
    src.add_argument('--transaction',type=Path,help='Successful transaction directory containing post_rename_audit')
    src.add_argument('--audit',type=Path,help='Complete standardized filename audit directory')
    dst=p.add_mutually_exclusive_group(required=True)
    dst.add_argument('--output',type=Path,help='Create new reference JSON; existing files are never overwritten')
    dst.add_argument('--compare',type=Path,help='Compare to existing reviewed JSON, without modifying it')
    p.add_argument('--profile',choices=['standardized','standardized_consolidated'],default='standardized_consolidated')
    args=p.parse_args(argv)
    if args.compare and not args.compare.is_file():
        p.error('Approved reference JSON does not exist. Use --output to capture and review the first baseline.')
    if args.output and args.output.exists():
        raise FileExistsError('Reference already exists; do not overwrite reviewed baselines')
    transaction=None
    if args.transaction:
        transaction=args.transaction.resolve()
        result=json.loads((transaction/'transaction_result.json').read_text(encoding='utf-8'))
        summary=json.loads((transaction/'transaction_summary.json').read_text(encoding='utf-8'))
        if not result.get('complete') or result.get('rolled_back') or not summary.get('complete') or summary.get('deferred')!=0:
            raise ValueError('Reference requires a committed transaction with no deferred changes')
        report=transaction/'post_rename_audit'
    else: report=args.audit.resolve()
    audit,info,sha=read_audit(report)
    if not info.get('audit_sha256'): raise ValueError('A complete v0.5+ full-audit SHA-256 is required')
    cfg=RunConfig.from_output(info['etl_output_root'])
    # Check all ETL receipts and ancestor/checkpoint hashes, including stages not
    # directly used to compute the portable reference digests.
    from opensarship.pipeline import _verify_checkpoint
    for phase in range(2,10):
        _verify_checkpoint(cfg,phase)
        if sha256_file(cfg.checkpoint(phase))!=info['etl_checkpoint_sha256'][str(phase)]:
            raise ValueError(f'Audit checkpoint digest differs: {phase}')
    compiled=load_tables(cfg,7,['df_compiled','df_compiled_images'])
    char=load_tables(cfg,8,['df_image_characteristics','df_image_research_eligibility'])
    result=snapshot_manifest(audit,compiled['df_compiled'],compiled['df_compiled_images'],char['df_image_characteristics'],profile=args.profile)
    ships=load_tables(cfg,4,['df_ships'])['df_ships']
    placeholders=int(ships.flag_callsign_repaired_placeholder.sum())
    if placeholders!=14: raise ValueError(f'Expected 14 repaired callsign placeholders; observed {placeholders}')
    result['counts']['repaired_callsign_placeholders']=placeholders
    # Recompute v0.6 eligibility from verified older characterization tables;
    # record old observed exclusions separately, not as a new measurement.
    result['evidence']={'audit_sha256':sha,'checkpoint_sha256':info['etl_checkpoint_sha256'],
                        'checkpoint_reported_exclusions':int(char['df_image_research_eligibility'].flag_research_excluded.sum()),
                        'eligibility_policy':'v0.6.0 recomputed from verified characterization'}
    if transaction:
        mapping=transaction/'applied_image_mapping.csv.gz'
        m=pd.read_csv(mapping,dtype=str,keep_default_na=False,encoding='utf-8-sig')
        a=audit.loc[audit.file_kind.eq('image')].set_index('original_image_id')
        if not m.actual_image_id.is_unique or set(m.actual_image_id)!=set(a.index):
            raise ValueError('Committed mapping does not cover every image')
        ordered=a.loc[m.actual_image_id].reset_index(drop=True)
        for l,r in [('actual_dataset_relative_path','original_dataset_relative_path'),('sha256','sha256'),('actual_source_image_id','original_source_image_id'),('observation_id','observation_id'),('xml_record_id','xml_record_id'),('resolved_polarization','resolved_polarization')]:
            if not m[l].reset_index(drop=True).eq(ordered[r]).all(): raise ValueError(f'Committed mapping mismatch: {l}')
        result['evidence'].update(transaction_summary_sha256=sha256_file(transaction/'transaction_summary.json'),applied_mapping_sha256=sha256_file(mapping),approved_audit_sha256=summary['approved_audit_sha256'])
        inferred=m.original_dataset_relative_path.str.contains(r'_y\d+\.jpg$',case=False,regex=True)
        # Preserve the exact previously ambiguous integer suffix decisions.
        decisions=m.loc[inferred,['original_dataset_relative_path','actual_dataset_relative_path','observation_id','xml_record_id','sha256','resolved_polarization','original_polarization_source','actual_polarization_source','original_content_status']]
        if len(decisions)!=585 or not decisions.resolved_polarization.eq('VV').all(): raise ValueError('Unexpected inferred JPEG decision population')
        result['evidence']['inferred_vv_decisions']=digest_rows(decisions,list(decisions.columns),['original_dataset_relative_path'])
    if args.compare:
        reference=json.loads(args.compare.read_text(encoding='utf-8'))
        changed=compare_reference(reference,result)
        if changed:
            print('Reference comparison: FAILED — '+', '.join(changed)); return 2
        print('Reference comparison: PASSED — counts, file bytes/paths, associations, groups and research eligibility'); return 0
    if args.output.exists(): raise FileExistsError('Reference already exists; do not overwrite reviewed baselines')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as f:
        json.dump(result,f,indent=2,sort_keys=True); f.write('\n')
    print(f'Reference captured: {args.output}. Inspect and commit this explicitly reviewed JSON.')
    return 0


if __name__=='__main__': sys.exit(main())
