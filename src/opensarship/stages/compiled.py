"""Migrated research stage: compiled.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_07_Master_Pandas_DataFrame_Construction(1).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
import hashlib, json
import pandas as pd
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)

def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            digest.update(chunk)
    return digest.hexdigest()

phase2 = read_checkpoint(PHASE2_CHECKPOINT_FILE, compression='gzip')
assert phase2['phase'] == 2
configuration = phase2['configuration']
CODE_ROOT = Path(configuration['code_root'])
DATA_ROOT = Path(configuration['data_root'])
OUTPUT_ROOT = Path(configuration['output_root'])
DATASET_PATHS = {k: Path(v) for k,v in configuration['dataset_paths'].items()}
PHASE3_CHECKPOINT_FILE = OUTPUT_ROOT / 'xml_audit' / 'opensarship_xml_audit.json.gz'
PHASE4_CHECKPOINT_FILE = OUTPUT_ROOT / 'metadata' / 'opensarship_metadata.json.gz'
phase3 = read_checkpoint(PHASE3_CHECKPOINT_FILE, compression='gzip')
phase4 = read_checkpoint(PHASE4_CHECKPOINT_FILE, compression='gzip')
parent_hashes = {f'phase{i}_sha256': sha256_file(path) for i,path in [(2,PHASE2_CHECKPOINT_FILE),(3,PHASE3_CHECKPOINT_FILE),(4,PHASE4_CHECKPOINT_FILE)]}
assert phase3['phase'] == 3 and phase3['checkpoint_version'] == '1.1'
assert phase4['phase'] == 4 and phase4['checkpoint_version'] == '1.0'
assert phase3['phase2_sha256'] == parent_hashes['phase2_sha256']
assert phase4['phase2_sha256'] == parent_hashes['phase2_sha256']
assert phase4['phase3_sha256'] == parent_hashes['phase3_sha256']
assert phase3['dataframes']['df_phase3_readiness']['flag_matches_target'].all()
assert phase4['structural_ready'] and phase4['dataframes']['df_phase4_readiness']['flag_matches_target'].all()
for checkpoint in (phase2,phase3,phase4):
    for name,frame in checkpoint['dataframes'].items():
        globals()[name] = frame


import numpy as np
for phase_number in (5,6):
    path=_run_config.checkpoint(phase_number)
    checkpoint=read_checkpoint(path,compression='gzip')
    assert checkpoint['phase']==phase_number and checkpoint['checkpoint_version']=='1.0'
    assert all(checkpoint[k]==v for k,v in parent_hashes.items()), f'Phase {phase_number} lineage mismatch'
    assert checkpoint['structural_ready'] and checkpoint['dataframes'][f'df_phase{phase_number}_readiness']['flag_matches_target'].all()
    parent_hashes[f'phase{phase_number}_sha256']=sha256_file(path)
    globals()[f'PHASE{phase_number}_CHECKPOINT_FILE']=path
    globals()[f'phase{phase_number}']=checkpoint
    for name,frame in checkpoint['dataframes'].items(): globals()[name]=frame

PHASE7_OUTPUT_ROOT=OUTPUT_ROOT/'compiled'
PHASE7_OUTPUT_ROOT.mkdir(parents=True,exist_ok=True)
O=df_observation_metadata; I=df_image_metadata; J=df_uint8_metadata
R=df_redundancy_groups; H=df_file_hash_audit; Q=df_jpeg_content_audit

def require_key(frame,keys,label):
    assert frame[keys].notna().all().all(), f'{label}: null key {keys}'
    assert not frame.duplicated(keys).any(), f'{label}: duplicate key {keys}'

def same_keys(left,right,keys,label):
    require_key(left,keys,label+' left'); require_key(right,keys,label+' right')
    assert len(left)==len(right),f'{label}: different lengths'
    a=left[keys].merge(right[keys],on=keys,how='outer',validate='one_to_one',indicator=True)
    assert a['_merge'].eq('both').all(), f'{label}: different key sets'

def equal_values(a,b):
    return (a.eq(b).fillna(False) | (a.isna() & b.isna())).astype(bool)

# Compare shared attributes, never silently choose one of conflicting copies.
def attach_checked(left,right,keys,label):
    require_key(right,keys,label+' lookup')
    shared=[c for c in right.columns if c in left.columns and c not in keys]
    if shared:
        audit=left[keys+shared].merge(right[keys+shared],on=keys,how='left',validate='many_to_one',suffixes=('_left','_right'),indicator=True)
        assert audit['_merge'].eq('both').all(),f'{label}: missing lookup'
        for c in shared:
            assert equal_values(audit[c+'_left'],audit[c+'_right']).all(),f'{label}: conflicting {c}'
    extra=[c for c in right.columns if c not in left.columns]
    out=left.merge(right[keys+extra],on=keys,how='left',validate='many_to_one',indicator='_phase7_join')
    assert len(out)==len(left) and out['_phase7_join'].eq('both').all(),f'{label}: join failure'
    return out.drop(columns='_phase7_join')

same_keys(O,R,['observation_id'],'observation/redundancy')
same_keys(O,df_vessel_identity,['observation_id'],'observation/vessel identity')
same_keys(O,df_ship_raw,['xml_record_id'],'raw XML provenance')
same_keys(J,Q,['filepath'],'JPEG comparison')
require_key(I,['filepath'],'source images'); require_key(J,['filepath'],'JPEG images')
assert set(I.filepath).isdisjoint(J.filepath)
assert J.flag_jpeg_metadata_supported.all() and J.linked_observation_id.notna().all()
assert set(I.observation_id)==set(O.observation_id)
assert set(J.linked_observation_id)<=set(O.observation_id)
assert set(H.filepath)==set(I.filepath)|set(J.filepath) and H.filepath.is_unique
print('Checkpoint lineage verified.')
print(f'Observations: {len(O):,}')
print(f'Source images: {len(I):,}')
print(f'Standalone JPEGs: {len(J):,}')

# Original notebook cell 4
GROUP_COLS=['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_vessel_id','split_group_id']
df_compiled=attach_checked(O.copy(),R,['observation_id'],'redundancy groups')
df_compiled=attach_checked(df_compiled,df_vessel_identity[['observation_id','identity_mmsi','identity_imo','flag_has_identity_evidence','flag_identity_conflict','vessel_candidate_group_id']],['observation_id'],'vessel evidence')
raw_cols=['raw_AISShipInformation__Length','raw_AISShipInformation__Width','raw_AISShipInformation__Ship_Type','raw_MarineTrafficInformation__Length_overall','raw_MarineTrafficInformation__Breadth_extreme','raw_MarineTrafficInformation__Elaborated_type','raw_SARShipInformation__Manual_Length']
df_compiled=attach_checked(df_compiled,df_ship_raw[['xml_record_id',*raw_cols]],['xml_record_id'],'raw target provenance')
# Add group sizes and conflict diagnostics without changing group assignments.
vessel_lookup=df_vessel_groups.rename(columns={c:'vessel_group_'+c for c in df_vessel_groups.columns if c!='vessel_candidate_group_id'})
df_compiled=attach_checked(df_compiled,vessel_lookup,['vessel_candidate_group_id'],'vessel group statistics')
for col in GROUP_COLS:
    df_compiled[f'{col}_size']=df_compiled.groupby(col)['observation_id'].transform('size').astype('Int64')
assert df_compiled[GROUP_COLS].notna().all().all()
assert df_compiled.canonical_candidate_size.eq(df_compiled.canonical_observation_id_size).all()
assert df_compiled.split_group_acquisition_id.eq(df_compiled.data_take_group_id).all()
assert df_compiled.split_group_vessel_id.eq(df_compiled.vessel_candidate_group_id).all()
# Canonical group label and dimension variability are diagnostics, not a consensus label.
metrics=['ais_ship_type_group','mt_elaborated_type','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m']
cg=df_compiled.groupby('canonical_observation_id')
df_compiled_canonical_groups=cg.agg(observation_count=('observation_id','size'),scene_count=('scene_id','nunique'),data_take_count=('data_take_group_id','nunique'),dataset_count=('dataset','nunique'),vessel_candidate_count=('vessel_candidate_group_id','nunique'),observation_ids=('observation_id',lambda x:tuple(sorted(x)))).reset_index()
for col in metrics:
    stat=cg[col].nunique().rename(f'{col}_distinct_nonnull').reset_index()
    df_compiled_canonical_groups=df_compiled_canonical_groups.merge(stat,on='canonical_observation_id',validate='one_to_one')
for col in ['ais_ship_type_group','mt_elaborated_type']:
    df_compiled_canonical_groups[f'flag_{col}_variation']=df_compiled_canonical_groups[f'{col}_distinct_nonnull'].gt(1)
print('Compiled observations:',len(df_compiled)); print('Canonical candidate groups:',len(df_compiled_canonical_groups));print('Vessel candidate groups:',df_compiled.vessel_candidate_group_id.nunique())
display(df_compiled_canonical_groups.groupby('observation_count').size().rename('canonical_groups').to_frame())

# Original notebook cell 6
# Source and JPEG tables are projected onto a common schema, preserving raw metadata links.
base=['dataset','relative_path','filepath','filename','size_bytes','filename_ship_type','xml_record_id']
src=I[base+['observation_id','image_representation','polarization','scene_id','product_type','data_take_group_id','polarization_code']].copy()
src['filename_polarization_raw']=I['filename_polarization'] if 'filename_polarization' in I else I.polarization
src['resolved_polarization']=src.polarization
src['resolved_polarization_source']=I['polarization_source'] if 'polarization_source' in I else 'phase2_source_resolution'
src['source_dataset']=src.dataset
src['source_filepath']=src.filepath
src['source_image_link_status']='source_inventory'
src['content_status']='not_applicable'
src['standalone_group_id']=pd.NA
src['candidate_source_filepath']=pd.NA
jpg=J[base+['linked_observation_id','linked_polarization','linked_polarization_source','polarization','candidate_scene_id','candidate_product_type','candidate_data_take_group_id','candidate_polarization_code','candidate_source_dataset','candidate_source_filepath','standalone_group_id','jpeg_metadata_link_status','filename_int_1','filename_int_2','filename_int_3','filename_int_4','filename_suffix']].copy().rename(columns={'linked_observation_id':'observation_id','linked_polarization':'resolved_polarization','linked_polarization_source':'resolved_polarization_source','candidate_scene_id':'scene_id','candidate_product_type':'product_type','candidate_data_take_group_id':'data_take_group_id','candidate_polarization_code':'polarization_code','candidate_source_dataset':'source_dataset','jpeg_metadata_link_status':'source_image_link_status'})
jpg['filename_polarization_raw']=J.filename_suffix
jpg['image_representation']='Standalone_Uint8'
jpg['source_filepath']=jpg.candidate_source_filepath
q=Q.rename(columns={'polarization':'resolved_polarization','error':'comparison_error'})
jpg=attach_checked(jpg,q,['filepath'],'JPEG content audit')
# Audit association keys and shared file sizes. No file is read again here.
cat=pd.concat([src,jpg],ignore_index=True,sort=False)
same_keys(cat,H,['filepath'],'image catalog/file audit')
cat=attach_checked(cat,H,['filepath'],'file hash/gray audit')
meta_cols=['observation_id','dataset','scene_id','product_type','data_take_group_id','polarization_code','xml_record_id',*GROUP_COLS,'flag_has_identity_evidence','flag_identity_conflict','flag_canonical_component_conflict','ais_ship_type_group','mt_elaborated_type','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m']
lookup=df_compiled[meta_cols].rename(columns={'dataset':'source_dataset'})
cat=attach_checked(cat,lookup,['observation_id'],'catalog/compiled metadata')
# Deterministic ID independent of absolute Windows root.
cat['image_id']=['image|'+hashlib.sha256(json.dumps([a,b],ensure_ascii=False,separators=(',',':')).encode('utf-8')).hexdigest() for a,b in zip(cat.dataset,cat.relative_path)]
require_key(cat,['image_id'],'catalog image IDs')
# Check against the redundancy analysis grouping tables, not merely the new compiled merge.
for frame in [df_phase6_image_groups,df_phase6_uint8_groups]:
    sub=cat.loc[cat.filepath.isin(frame.filepath),['filepath','observation_id',*GROUP_COLS]]
    same_keys(sub,frame,['filepath'],'catalog/phase6 grouping')
    attach_checked(sub,frame[['filepath','observation_id',*GROUP_COLS]],['filepath'],'phase6 grouping evidence')
source_lookup=cat.loc[cat.image_representation.ne('Standalone_Uint8'),['filepath','image_id','observation_id','image_representation','resolved_polarization']].rename(columns={'filepath':'source_filepath','image_id':'source_image_id','observation_id':'source_observation_check','image_representation':'source_representation_check','resolved_polarization':'source_polarization_check'})
cat=attach_checked(cat,source_lookup,['source_filepath'],'source image identity')
is_jpeg=cat.image_representation.eq('Standalone_Uint8')
assert cat.observation_id.eq(cat.source_observation_check).all()
assert cat.loc[is_jpeg,'source_representation_check'].eq('Patch_Uint8').all()
assert equal_values(cat.resolved_polarization,cat.source_polarization_check).all()
cat['flag_content_supported_native']=is_jpeg & cat.content_status.isin(['exact_native_grayscale','high_native_similarity'])
cat['flag_jpeg_content_review']=is_jpeg & ~cat.flag_content_supported_native
cat['flag_gray_geometry_available']=cat.gray_status.eq('ok') & cat.gray_width_px.notna() & cat.gray_height_px.notna()
cat['flag_gray_single_pixel']=cat.flag_gray_geometry_available & cat.gray_width_px.eq(1) & cat.gray_height_px.eq(1)
cat['flag_gray_non_square']=cat.flag_gray_geometry_available & cat.gray_width_px.ne(cat.gray_height_px)
# Unknown low-information status for non-decoded numerical or RGB files remains nullable.
cat['flag_gray_low_information']=cat.gray_informative.astype('boolean').eq(False).where(cat.flag_gray_geometry_available,pd.NA)
df_compiled_images=cat.drop(columns=['source_observation_check','source_representation_check','source_polarization_check']).sort_values(['dataset','relative_path']).reset_index(drop=True)
print('Physical images:',len(df_compiled_images)); display(df_compiled_images.groupby(['dataset','image_representation']).size().rename('files').to_frame())

# Original notebook cell 8
M=df_compiled_images
# Named paths for each representation/polarization, with stable columns even when absent in a subset.
POL=['VV','VH','HH','HV']
REP={'Patch':'patch','Patch_Cal':'patch_cal','Patch_RGB':'patch_rgb','Patch_Uint8':'patch_uint8','Standalone_Uint8':'standalone_uint8'}
slot_cols=['filepath_patch','filepath_patch_cal']+[f'filepath_{REP[r]}_{p.lower()}' for r in ['Patch_RGB','Patch_Uint8','Standalone_Uint8'] for p in POL]
slots=M[['observation_id','image_representation','resolved_polarization','filepath']].copy()
slots['path_slot']=['filepath_'+REP[r]+('' if r in ('Patch','Patch_Cal') else '_'+str(p).lower()) for r,p in zip(slots.image_representation,slots.resolved_polarization)]
assert slots.path_slot.isin(slot_cols).all(), 'Unexpected representation/polarization slot'
require_key(slots,['observation_id','path_slot'],'compiled path slots')
wide=slots.pivot(index='observation_id',columns='path_slot',values='filepath').reindex(columns=slot_cols).reset_index()
wide.columns.name=None
df_compiled=attach_checked(df_compiled,wide,['observation_id'],'wide path slots')
counts=M.assign(source_file=M.image_representation.ne('Standalone_Uint8'),jpeg_file=M.image_representation.eq('Standalone_Uint8')).groupby('observation_id').agg(compiled_source_image_count=('source_file','sum'),compiled_jpeg_image_count=('jpeg_file','sum'),compiled_native_supported_jpeg_count=('flag_content_supported_native','sum'),compiled_jpeg_review_count=('flag_jpeg_content_review','sum')).reset_index()
df_compiled=attach_checked(df_compiled,counts,['observation_id'],'catalog counts')
df_compiled['flag_has_jpeg']=df_compiled.compiled_jpeg_image_count.gt(0)
df_compiled['flag_all_jpeg_native_supported']=df_compiled.compiled_native_supported_jpeg_count.eq(df_compiled.compiled_jpeg_image_count).where(df_compiled.flag_has_jpeg,pd.NA).astype('boolean')
# Availability and provisional task flags, independently evaluated for each source.
TARGETS={'ais_length':'ais_length_m','ais_width':'ais_width_m','mt_length':'mt_length_overall_m','mt_width':'mt_breadth_extreme_m','sar_manual_length':'sar_manual_length_m'}
for task,col in TARGETS.items():
    x=pd.to_numeric(df_compiled[col],errors='coerce').to_numpy(dtype=float,na_value=np.nan)
    df_compiled[f'flag_target_{task}_available']=np.isfinite(x)&(x>0)
    df_compiled[f'flag_task_{task}_candidate']=df_compiled[f'flag_target_{task}_available']
for family in ['ais','mt']:
    df_compiled[f'flag_target_{family}_geometry_available']=df_compiled[f'flag_target_{family}_length_available'] & df_compiled[f'flag_target_{family}_width_available']
    df_compiled[f'flag_task_{family}_geometry_candidate']=df_compiled[f'flag_target_{family}_geometry_available'] & ~df_compiled[f'flag_{family}_width_gt_length'].fillna(False)
for short,col in [('ais_class','ais_ship_type_group'),('mt_class','mt_elaborated_type')]:
    labels=df_compiled[col].astype('string').str.strip()
    df_compiled[f'flag_target_{short}_available']=labels.notna() & labels.ne('').fillna(False)
    usable=df_compiled[f'flag_target_{short}_available'] & ~labels.str.casefold().isin(['unknown','unmapped','reserved','unspecified','na','n/a','nan','-'])
    if short=='ais_class': usable &= df_compiled.filename_ais_class_status.eq('match')
    df_compiled[f'flag_task_{short}_candidate']=usable.fillna(False)
TASKS=[*TARGETS,'ais_geometry','mt_geometry','ais_class','mt_class']
# Propagate flags only, leaving the complete target provenance at observation level.
flag_cols=[f'flag_{prefix}_{task}_{suffix}' for task in TASKS for prefix,suffix in [('target','available'),('task','candidate')]]
df_compiled_images=attach_checked(df_compiled_images,df_compiled[['observation_id',*flag_cols]],['observation_id'],'task availability flags')
print('Wide path columns:',len(slot_cols));print('Non-null path entries:',int(df_compiled[slot_cols].notna().sum().sum()))

# Original notebook cell 10
rows=[]
for name,frame in [('all_observations',df_compiled),('metadata_supported_jpeg_subset',df_compiled.loc[df_compiled.flag_has_jpeg])]:
    for (dataset,product),g in list(frame.groupby(['dataset','product_type']))+[(('ALL','ALL'),frame)]:
        for task in TASKS:
            a=g[f'flag_target_{task}_available']; b=g[f'flag_task_{task}_candidate']
            rows.append(dict(population=name,dataset=dataset,product_type=product,task=task,observations=len(g),available=int(a.sum()),provisional_candidates=int(b.sum()),candidate_canonical_groups=g.loc[b,'canonical_observation_id'].nunique(),candidate_acquisitions=g.loc[b,'split_group_acquisition_id'].nunique(),candidate_vessel_groups=g.loc[b,'split_group_vessel_id'].nunique(),candidate_strict_groups=g.loc[b,'split_group_id'].nunique()))
df_compiled_task_summary=pd.DataFrame(rows)
df_compiled_task_summary['candidate_pct']=100*df_compiled_task_summary.provisional_candidates/df_compiled_task_summary.observations
# Actual physical file population is independent of source partition identity.
df_compiled_image_summary=df_compiled_images.groupby(['dataset','source_dataset','product_type','image_representation','resolved_polarization'],dropna=False).agg(files=('image_id','size'),observations=('observation_id','nunique'),gray_dimensions_available=('flag_gray_geometry_available','sum'),gray_single_pixel=('flag_gray_single_pixel','sum'),gray_non_square=('flag_gray_non_square','sum'),jpeg_native_supported=('flag_content_supported_native','sum'),jpeg_review=('flag_jpeg_content_review','sum')).reset_index()
rows=[]
for scheme in GROUP_COLS:
    counts=df_compiled.groupby(scheme).size()
    rows.append(dict(grouping=scheme,groups=len(counts),largest_group=int(counts.max()),largest_fraction=float(counts.max()/len(df_compiled)),flag_multiple_groups=len(counts)>1))
df_compiled_group_summary=pd.DataFrame(rows)
# Per-column data dictionary: all compiled metadata is excluded from the default model input.
optional_sensor={'range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_radar_frequency_mhz','product_type','polarization_code','metadata_srgr_flag','metadata_sample_type'}
label_cols=set(TARGETS.values())|{'ais_ship_type_group','mt_elaborated_type'}
rows=[]
for table,frame in [('df_compiled',df_compiled),('df_compiled_images',df_compiled_images)]:
    for col in frame.columns:
        role='metadata_or_diagnostic'
        if col in label_cols: role='supervised_target_only'
        elif col in optional_sensor: role='optional_sensor_input_separate_experiment'
        elif col in GROUP_COLS or col.endswith('_id') or col.startswith('identity_'): role='identity_or_grouping_only'
        elif col.startswith('filepath') or col.endswith('filepath') or col in ['relative_path','filename']: role='file_locator_only_not_text_input'
        elif col.startswith(('raw_','status_','flag_','derived_')): role='provenance_or_diagnostic_only'
        rows.append(dict(table=table,column=col,dtype=str(frame[col].dtype),non_null=int(frame[col].notna().sum()),null_count=int(frame[col].isna().sum()),role=role,default_model_feature=False))
df_compiled_schema=pd.DataFrame(rows)
# Long per-class counts; no taxonomy remapping, minimum-support threshold, or representative selection.
class_rows=[]
for label,task in [('ais_ship_type_group','ais_class'),('mt_elaborated_type','mt_class')]:
    for name,g in df_compiled.dropna(subset=[label]).groupby(label):
        valid=g.loc[g[f'flag_task_{task}_candidate']]
        class_rows.append(dict(target=label,label=name,observations=len(g),provisional_candidates=len(valid),canonical_groups=valid.canonical_observation_id.nunique(),acquisition_groups=valid.split_group_acquisition_id.nunique(),vessel_groups=valid.split_group_vessel_id.nunique()))
df_compiled_class_support=pd.DataFrame(class_rows)
display(df_compiled_task_summary.loc[df_compiled_task_summary.dataset.eq('ALL')].round(3));display(df_compiled_group_summary)
if df_compiled.split_group_id.nunique()<2: print('ADVISORY: combined strict grouping has one component; no full-population strict split is possible.')

# Original notebook cell 12
require_key(df_compiled,['observation_id'],'compiled'); require_key(df_compiled_images,['filepath'],'compiled catalog'); require_key(df_compiled_images,['image_id'],'compiled image IDs')
same_keys(df_compiled,O,['observation_id'],'compiled/Phase5 observations')
# Confirm all original observation columns survive unchanged (including collection-valued columns).
orig=O.sort_values('observation_id').reset_index(drop=True)
current=df_compiled[O.columns].sort_values('observation_id').reset_index(drop=True)
pd.testing.assert_frame_equal(orig,current,check_exact=True,check_dtype=True)
M=df_compiled_images; is_jpeg=M.image_representation.eq('Standalone_Uint8')
map_master=df_compiled.set_index('observation_id')
map_file=M.set_index('filepath')
checks=[('compiled_observation_rows',len(df_compiled),len(O)),('unique_compiled_observation_ids',df_compiled.observation_id.nunique(),len(O)),('unique_raw_xml_links',df_compiled.xml_record_id.nunique(),len(O)),('catalog_physical_files',len(M),len(I)+len(J)),('unique_image_ids',M.image_id.nunique(),len(M)),('source_image_rows',int((~is_jpeg).sum()),len(I)),('standalone_jpeg_rows',int(is_jpeg.sum()),len(J)),('catalog_observation_links',int(M.observation_id.isin(df_compiled.observation_id).sum()),len(M)),('catalog_source_image_links',int(M.source_image_id.notna().sum()),len(M)),('file_hashes_present',int(M.file_sha256.notna().sum()),len(M)),('file_audit_ok',int(M.file_status.eq('ok').sum()),len(M)),('visual_grayscale_decodes_ok',int(M.gray_status.eq('ok').sum()),int(I.image_representation.eq('Patch_Uint8').sum())+len(J)),('source_image_count_conservation',int(df_compiled.compiled_source_image_count.sum()),len(I)),('jpeg_image_count_conservation',int(df_compiled.compiled_jpeg_image_count.sum()),len(J)),('source_count_per_observation_agreement',int(df_compiled.compiled_source_image_count.eq(df_compiled.image_count).sum()),len(O)),('jpeg_count_per_observation_agreement',int(df_compiled.compiled_jpeg_image_count.eq(df_compiled.metadata_supported_jpeg_count).sum()),len(O)),('wide_path_slot_conservation',int(df_compiled[slot_cols].notna().sum().sum()),len(M)),('canonical_groups_preserved',df_compiled.canonical_observation_id.nunique(),R.canonical_observation_id.nunique()),('vessel_groups_preserved',df_compiled.vessel_candidate_group_id.nunique(),R.vessel_candidate_group_id.nunique()),('strict_groups_preserved',df_compiled.split_group_id.nunique(),R.split_group_id.nunique()),('canonical_groups_repeated_scene',int(df_compiled.duplicated(['canonical_observation_id','scene_id']).sum()),0)]
for col in GROUP_COLS:
    checks.append((f'catalog_{col}_agreement',int(equal_values(M[col],M.observation_id.map(map_master[col])).sum()),len(M)))
    checks.append((f'jpeg_source_{col}_agreement',int(equal_values(M.loc[is_jpeg,col],M.loc[is_jpeg,'source_filepath'].map(map_file[col])).sum()),len(J)))
edge=df_split_constraint_edges
checks.append(('strict_constraint_edge_violations',int((edge.observation_id_a.map(map_master.split_group_id)!=edge.observation_id_b.map(map_master.split_group_id)).sum()),0))
checks.append(('candidate_flags_without_available_target',sum(int((df_compiled[f'flag_task_{task}_candidate'] & ~df_compiled[f'flag_target_{task}_available']).sum()) for task in TASKS),0))
df_phase7_readiness=pd.DataFrame(checks,columns=['check','observed','expected']);df_phase7_readiness['flag_matches_target']=df_phase7_readiness.observed.eq(df_phase7_readiness.expected)
metrics=[('product_specific_observations',len(df_compiled)),('canonical_candidate_groups',df_compiled.canonical_observation_id.nunique()),('candidate_vessel_groups',df_compiled.vessel_candidate_group_id.nunique()),('observations_without_identity_evidence',int((~df_compiled.flag_has_identity_evidence).sum())),('identity_conflict_observations',int(df_compiled.flag_identity_conflict.sum())),('identity_conflict_groups',df_compiled.loc[df_compiled.flag_identity_conflict,'vessel_candidate_group_id'].nunique()),('jpeg_native_supported',int(M.flag_content_supported_native.sum())),('jpeg_content_review_including_low_information',int(M.flag_jpeg_content_review.sum())),('strict_split_groups',df_compiled.split_group_id.nunique()),('canonical_groups_with_ais_class_variation',int(df_compiled_canonical_groups.flag_ais_ship_type_group_variation.sum())),('canonical_groups_with_mt_class_variation',int(df_compiled_canonical_groups.flag_mt_elaborated_type_variation.sum()))]
df_phase7_review_metrics=pd.DataFrame(metrics,columns=['metric','count'])
display(df_phase7_readiness);display(df_phase7_review_metrics)
print('Structural checks passed:',int(df_phase7_readiness.flag_matches_target.sum()),'/',len(df_phase7_readiness))

# Original notebook cell 14
PRIMARY=['df_compiled','df_compiled_images','df_compiled_canonical_groups']
REPORTS=['df_compiled_task_summary','df_compiled_image_summary','df_compiled_group_summary','df_compiled_schema','df_compiled_class_support','df_phase7_readiness','df_phase7_review_metrics']
PHASE7_TABLES={name:globals()[name] for name in PRIMARY+REPORTS}
export_rows=[]
if _run_config.export_csv:
    for name,frame in PHASE7_TABLES.items():
        folder=PHASE7_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports'); folder.mkdir(exist_ok=True)
        path=folder/f'{name}.csv'
        export_df=frame.copy()
        for col in export_df.select_dtypes(include='object').columns:
            export_df[col]=export_df[col].map(lambda v:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,tuple,dict)) else v)
        export_df.to_csv(path,index=False,encoding='utf-8-sig')
        # Read all records without requiring CSV to preserve native datatypes.
        restored_csv=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert restored_csv.shape==frame.shape and list(restored_csv.columns)==list(frame.columns),name
        export_rows.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE7_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),size_bytes=path.stat().st_size,sha256=sha256_file(path)))
        del export_df,restored_csv
checkpoint=dict(phase=7,checkpoint_version='1.0',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE),phase3_checkpoint=str(PHASE3_CHECKPOINT_FILE),phase4_checkpoint=str(PHASE4_CHECKPOINT_FILE),phase5_checkpoint=str(PHASE5_CHECKPOINT_FILE),phase6_checkpoint=str(PHASE6_CHECKPOINT_FILE),**parent_hashes,structural_ready=bool(df_phase7_readiness.flag_matches_target.all()),standalone_content_verified=False,cross_product_redundancy_verified=False,dataframes=PHASE7_TABLES)
checkpoint_path=PHASE7_OUTPUT_ROOT/'opensarship_compiled.json.gz'
write_checkpoint(checkpoint,checkpoint_path,compression='gzip')
restored=read_checkpoint(checkpoint_path,compression='gzip')
for name,frame in PHASE7_TABLES.items(): pd.testing.assert_frame_equal(frame,restored['dataframes'][name],check_dtype=True,check_exact=True)
del restored
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=checkpoint_path.name,checkpoint_sha256=sha256_file(checkpoint_path),checkpoint_size_bytes=checkpoint_path.stat().st_size,exports=export_rows,readiness=df_phase7_readiness.to_dict('records'),review_metrics=df_phase7_review_metrics.to_dict('records'),csv_files_validated=len(export_rows),checkpoint_exact_matches=len(PHASE7_TABLES))
with (PHASE7_OUTPUT_ROOT/'export_manifest.json').open('w',encoding='utf-8') as stream: json.dump(manifest,stream,indent=2,ensure_ascii=False)
print(f'Validated CSV exports: {len(export_rows)}; exact checkpoint matches: {len(PHASE7_TABLES)}')
print(f'Compressed checkpoint: {checkpoint_path.stat().st_size/1024**2:.2f} MiB')
print('Output:',PHASE7_OUTPUT_ROOT)
print('Ready for compiled dataset review' if checkpoint['structural_ready'] else 'Structural validation failed: review reports before advancing')
