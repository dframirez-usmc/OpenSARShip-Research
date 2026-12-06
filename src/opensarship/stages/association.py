"""Migrated research stage: association.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_05_Image_and_Metadata_Association(1).ipynb.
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
PHASE5_OUTPUT_ROOT = OUTPUT_ROOT / 'association'
PHASE5_OUTPUT_ROOT.mkdir(parents=True,exist_ok=True)

# Strict key validation prevents Pandas from matching null keys or multiplying rows.
def require_key(frame, cols, name):
    assert frame[cols].notna().all().all(), f'{name}: null key {cols}'
    assert not frame.duplicated(cols).any(), f'{name}: duplicate key {cols}'

def equal_nonnull(a,b):
    return (a.notna() & b.notna() & a.eq(b).fillna(False)).astype(bool)

require_key(df_observations,['observation_id'],'observations')
require_key(df_ships,['observation_id'],'ships')
require_key(df_ships,['xml_record_id'],'ship records')
require_key(df_scenes,['scene_id'],'scenes')
require_key(df_images,['dataset','relative_path'],'source images')
require_key(df_uint8,['dataset','relative_path'],'JPEGs')
require_key(df_uint8_associations,['standalone_group_id'],'standalone associations')
require_key(df_uint8_metadata_comparison,['standalone_group_id'],'metadata comparisons')
print('preceding processing steps checkpoint lineage verified.')
print(f'Products: {len(df_scenes):,}; observations: {len(df_observations):,}; source images: {len(df_images):,}; standalone JPEGs: {len(df_uint8):,}')

# Original notebook cell 4
OBS_KEYS=['observation_id','dataset','scene_id','product_type','center_x','center_y']
require_key(df_observations,OBS_KEYS,'observations')
require_key(df_ships,OBS_KEYS,'ships')
assert not (set(df_ships.columns)&set(df_observations.columns)-set(OBS_KEYS)), 'Unexpected overlapping ship/observation columns'
# Outer audit independently checks the key sets before left association.
df_observation_key_audit=df_observations[OBS_KEYS].merge(df_ships[OBS_KEYS],on=OBS_KEYS,how='outer',validate='one_to_one',indicator='ship_key_status')
df_observation_metadata=df_observations.merge(df_ships,on=OBS_KEYS,how='left',validate='one_to_one',indicator='ship_metadata_join_status')
SCENE_KEYS=['dataset','scene_id','product_type','data_take_group_id','polarization_code']
require_key(df_scenes,SCENE_KEYS,'scene metadata')
assert df_observation_metadata[SCENE_KEYS].notna().all().all()
# Preserve shared attributes from the observation inventory; verify expected polarization count and tuple membership.
scene_check=df_observation_metadata[['scene_id','expected_polarizations','expected_polarization_count']].merge(df_scenes[['scene_id','expected_polarizations','expected_polarization_count']],on='scene_id',how='left',validate='many_to_one',suffixes=('_obs','_scene'))
assert scene_check.expected_polarization_count_obs.eq(scene_check.expected_polarization_count_scene).all()
assert all(a==b for a,b in zip(scene_check.expected_polarizations_obs,scene_check.expected_polarizations_scene))
scene_add=[c for c in df_scenes.columns if c not in df_observation_metadata.columns]
df_observation_metadata=df_observation_metadata.merge(df_scenes[SCENE_KEYS+scene_add],on=SCENE_KEYS,how='left',validate='many_to_one',indicator='scene_metadata_join_status')
# Provisional filename aliases used for comparison only; raw taxonomy stays intact.
CLASS_ALIASES={'Dredging':'Dredging or underwater ops','Search':'Search and Rescue vessel'}
def comparison_class(series):
    return series.astype('string').str.strip().replace(CLASS_ALIASES).str.casefold()

def class_status(a,b):
    a=comparison_class(a); b=comparison_class(b)
    valid=a.notna() & b.notna() & ~b.isin(['unknown','unmapped','reserved','unspecified','']) & a.ne('').fillna(False)
    out=pd.Series('unassessable',index=a.index,dtype='string')
    out.loc[valid]='mismatch'
    out.loc[valid & a.eq(b).fillna(False)]='match'
    return out

df_observation_metadata['filename_ais_class_status']=class_status(df_observation_metadata.patch_filename_ship_type,df_observation_metadata.ais_ship_type_group)
# Reserved codes are deliberately unassessable for this diagnostic rather than treated as reliable labels.
# Native coordinate extents are not image sizes. Bounds are advisory only (SLC sub-swath geometry may differ).
x=df_observation_metadata.center_x; y=df_observation_metadata.center_y
w=df_observation_metadata.metadata_raster_width_px; h=df_observation_metadata.metadata_raster_height_px
known=x.notna()&y.notna()&w.notna()&h.notna()&w.gt(0).fillna(False)&h.gt(0).fillna(False)
# Inclusive upper bound permits possible 1-based coordinates; investigate outside values, do not drop.
df_observation_metadata['source_raster_center_bounds_status']='unassessable'
df_observation_metadata.loc[known,'source_raster_center_bounds_status']='within_nominal_bounds'
df_observation_metadata.loc[known & ((x.lt(0)|y.lt(0)|x.gt(w)|y.gt(h)).fillna(False)),'source_raster_center_bounds_status']='outside_nominal_bounds'
display(df_observation_key_audit.ship_key_status.value_counts())
display(df_observation_metadata.scene_metadata_join_status.value_counts())
display(df_observation_metadata.filename_ais_class_status.value_counts())

# Original notebook cell 6
FILE_METADATA_COLUMNS=['xml_record_id','ais_ship_type_code','ais_ship_type_group','mt_elaborated_type','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m','sar_datetime_utc','sar_longitude','sar_latitude','sar_incidence_angle_deg','ais_mmsi','ais_imo','range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_srgr_flag','metadata_sample_type','metadata_polarization_status','flag_ais_geometry_available','flag_mt_geometry_available','flag_record_replacement_character']
IMAGE_JOIN_KEYS=OBS_KEYS+['data_take_group_id','polarization_code']
assert df_images[IMAGE_JOIN_KEYS].notna().all().all()
require_key(df_observation_metadata,IMAGE_JOIN_KEYS,'observation lookup')
assert not set(FILE_METADATA_COLUMNS)&set(df_images.columns)
df_image_metadata=df_images.merge(df_observation_metadata[IMAGE_JOIN_KEYS+FILE_METADATA_COLUMNS],on=IMAGE_JOIN_KEYS,how='left',validate='many_to_one',indicator='image_metadata_join_status')
# Recheck slot membership as well as file conservation.
SLOT_KEYS=['observation_id','image_representation','slot_polarization']
slots=df_image_metadata.assign(slot_polarization=df_image_metadata.polarization.fillna('NOT_ENCODED')).groupby(SLOT_KEYS,dropna=False).size().rename('phase5_file_count').reset_index()
require_key(df_image_slot_validation,SLOT_KEYS,'inventory image slot audit')
df_phase5_slot_audit=df_image_slot_validation[SLOT_KEYS+['expected_file_count','observed_file_count','flag_slot_complete']].merge(slots,on=SLOT_KEYS,how='outer',validate='one_to_one',indicator='slot_recheck_status')
df_phase5_slot_audit['flag_slot_recheck_pass']=(df_phase5_slot_audit.slot_recheck_status.eq('both') & df_phase5_slot_audit.flag_slot_complete.eq(True) & df_phase5_slot_audit.phase5_file_count.eq(df_phase5_slot_audit.expected_file_count) & df_phase5_slot_audit.phase5_file_count.eq(df_phase5_slot_audit.observed_file_count)).fillna(False)
print(f'Image records: {len(df_image_metadata):,}; linked: {df_image_metadata.image_metadata_join_status.eq("both").sum():,}')
print(f'Image slots revalidated: {df_phase5_slot_audit.flag_slot_recheck_pass.sum():,} / {len(df_phase5_slot_audit):,}')

# Original notebook cell 8
INT_COLS=[f'filename_int_{i}' for i in range(1,5)]
RAW_DIM_COLS=['ais_length_raw_numeric','ais_width_raw_numeric']
GROUP_JOIN_KEYS=['standalone_group_id','candidate_observation_id',*INT_COLS]
# Compare the exact group key as well as its ID. The metadata normalization table contains supported candidates only.
comparisons=df_uint8_metadata_comparison[GROUP_JOIN_KEYS+['four_integer_match_status','metadata_match_status',*RAW_DIM_COLS]].copy()
assert comparisons[GROUP_JOIN_KEYS].notna().all().all()
require_key(comparisons,['standalone_group_id'],'metadata normalization supported group comparison')
df_uint8_group_metadata=df_uint8_associations.merge(comparisons,on=GROUP_JOIN_KEYS,how='left',validate='one_to_one',indicator='group_metadata_join_status')
# Recalculate the four-value match against independently normalized coordinate keys and metadata normalization raw AIS values.
obs_lookup=df_observation_metadata[['observation_id','dataset','scene_id','data_take_group_id','product_type','polarization_code','patch_filename_ship_type','center_x','center_y','xml_record_id']].rename(columns={c:f'linked_{c}' for c in ['dataset','scene_id','data_take_group_id','product_type','polarization_code','patch_filename_ship_type','center_x','center_y','xml_record_id']}).rename(columns={'observation_id':'candidate_observation_id'})
df_uint8_group_metadata=df_uint8_group_metadata.merge(obs_lookup,on='candidate_observation_id',how='left',validate='many_to_one',indicator='group_observation_join_status')
all_comparable=pd.Series(True,index=df_uint8_group_metadata.index)
all_match=all_comparable.copy()
for a,b in zip(INT_COLS,['linked_center_x','linked_center_y',*RAW_DIM_COLS]):
    left=df_uint8_group_metadata[a]; right=df_uint8_group_metadata[b]
    comparable=left.notna() & right.notna() & right.abs().lt(float('inf')).fillna(False)
    flag=equal_nonnull(left,right)&comparable
    df_uint8_group_metadata[f'flag_{a}_metadata_match']=flag
    all_comparable &= comparable; all_match &= flag
G=df_uint8_group_metadata
G['phase5_four_integer_status']='unassessable'
G.loc[all_comparable,'phase5_four_integer_status']='mismatch'
G.loc[all_comparable&all_match,'phase5_four_integer_status']='exact_match'
G['flag_phase4_comparison_reproduced']=equal_nonnull(G.four_integer_match_status,G.phase5_four_integer_status)
G['flag_group_source_identity_agreement']=(equal_nonnull(G.candidate_source_dataset,G.linked_dataset)&equal_nonnull(G.candidate_scene_id,G.linked_scene_id)&equal_nonnull(G.candidate_product_type,G.linked_product_type)&equal_nonnull(G.candidate_polarization_code,G.linked_polarization_code))
G['flag_group_class_agreement']=equal_nonnull(comparison_class(G.filename_ship_type),comparison_class(G.linked_patch_filename_ship_type))
POL_GROUPS={'Dual_VV_VH':{'DV'},'Dual_HH_HV':{'DH'},'Single_Unknown':{'SV','SH'},'Single_VV':{'SV'},'Single_HH':{'SH'}}
G['flag_group_polarization_agreement']=[pd.notna(p) and p in POL_GROUPS.get(g,set()) for g,p in zip(G.group_configuration,G.linked_polarization_code)]
G['flag_group_structural_link']=(G.association_status.eq('supported_candidate') & G.group_metadata_join_status.eq('both') & G.metadata_match_status.eq('both') & G.group_observation_join_status.eq('both') & G.flag_group_source_identity_agreement & G.flag_group_class_agreement & G.flag_group_polarization_agreement & G.flag_phase4_comparison_reproduced).fillna(False)
G['flag_group_metadata_supported']=G.flag_group_structural_link & G.phase5_four_integer_status.eq('exact_match')
G['group_link_status']='unresolved_structure'
G.loc[G.flag_group_structural_link,'group_link_status']='metadata_'+G.loc[G.flag_group_structural_link,'phase5_four_integer_status'].astype('string')
G.loc[G.flag_group_metadata_supported,'group_link_status']='metadata_supported_candidate'
# Verify file-level associations using exact source paths as found in the inventory inventory.
# No access to the image bytes is required. Null keys on the lookup side are forbidden.
source=df_image_metadata.loc[df_image_metadata.image_representation.eq('Patch_Uint8'),['filepath','observation_id','dataset','scene_id','product_type','polarization_code','polarization','data_take_group_id','filename_ship_type']].copy()
require_key(source,['filepath'],'source grayscale file lookup')
source=source.rename(columns={'filepath':'candidate_source_filepath',**{c:f'source_{c}' for c in source.columns if c!='filepath'}})
# Group link flags carry both exact and unresolved candidate outcomes.
prop=['standalone_group_id','candidate_observation_id','phase5_four_integer_status','flag_group_structural_link','flag_group_metadata_supported','group_link_status']
df_uint8_metadata=df_uint8.merge(G[prop],on=['standalone_group_id','candidate_observation_id'],how='left',validate='many_to_one',indicator='jpeg_group_join_status')
df_uint8_metadata=df_uint8_metadata.merge(source,on='candidate_source_filepath',how='left',validate='many_to_one',indicator='jpeg_source_join_status')
J=df_uint8_metadata
J['flag_source_reference_agreement']=(equal_nonnull(J.candidate_observation_id,J.source_observation_id)&equal_nonnull(J.candidate_source_dataset,J.source_dataset)&equal_nonnull(J.candidate_scene_id,J.source_scene_id)&equal_nonnull(J.candidate_product_type,J.source_product_type)&equal_nonnull(J.candidate_polarization_code,J.source_polarization_code)&equal_nonnull(J.candidate_data_take_group_id,J.source_data_take_group_id)&equal_nonnull(J.candidate_polarization,J.source_polarization)&equal_nonnull(comparison_class(J.filename_ship_type),comparison_class(J.source_filename_ship_type)))
# Explicit suffixes must agree; missing suffixes may be inferred only from an SV/SH source.
J['flag_jpeg_polarization_consistent']=(equal_nonnull(J.polarization,J.source_polarization) | (J.polarization.isna() & J.filename_suffix_kind.eq('numeric_y_suffix') & J.flag_suffix_repeats_int_2.eq(True) & J.source_polarization_code.isin(['SV','SH']) & equal_nonnull(J.candidate_polarization,J.source_polarization)))
J['flag_source_reference_unique']=J.candidate_source_filepath.notna() & ~J.candidate_source_filepath.duplicated(keep=False)
J['flag_jpeg_structural_link']=(J.jpeg_group_join_status.eq('both') & J.jpeg_source_join_status.eq('both') & J.flag_group_structural_link.eq(True) & J.flag_source_reference_agreement & J.flag_jpeg_polarization_consistent & J.flag_source_reference_unique).fillna(False)
J['flag_jpeg_metadata_supported']=J.flag_jpeg_structural_link & J.flag_group_metadata_supported.eq(True)
J['jpeg_metadata_link_status']='unresolved_structure'
J.loc[J.flag_jpeg_structural_link,'jpeg_metadata_link_status']='metadata_'+J.loc[J.flag_jpeg_structural_link,'phase5_four_integer_status'].astype('string')
J.loc[J.flag_jpeg_metadata_supported,'jpeg_metadata_link_status']='metadata_supported_candidate'
J['linked_observation_id']=J.candidate_observation_id.where(J.flag_jpeg_metadata_supported,pd.NA).astype('string')
J['linked_polarization']=J.source_polarization.where(J.flag_jpeg_metadata_supported,pd.NA).astype('string')
J['linked_polarization_source']=pd.Series(pd.NA,index=J.index,dtype='string')
J.loc[J.flag_jpeg_metadata_supported & J.polarization.notna(),'linked_polarization_source']='filename_and_source_agreement'
J.loc[J.flag_jpeg_metadata_supported & J.polarization.isna(),'linked_polarization_source']='candidate_single_pol_source'
# Final content verification remains explicitly not performed.
J['image_content_verification_status']='not_evaluated'
# Attach common labels only to metadata-supported links. Missing links do not match null keys.
lookup=df_observation_metadata[['observation_id',*FILE_METADATA_COLUMNS]].rename(columns={'observation_id':'linked_observation_id'})
require_key(lookup,['linked_observation_id'],'JPEG metadata lookup')
assert not set(FILE_METADATA_COLUMNS)&set(J.columns)
df_uint8_metadata=J.merge(lookup,on='linked_observation_id',how='left',validate='many_to_one',indicator='jpeg_metadata_join_status')
display(G.phase5_four_integer_status.value_counts())
display(G.group_link_status.value_counts())
display(df_uint8_metadata.jpeg_metadata_link_status.value_counts())
print('JPEG candidate source reference uniqueness:', int(df_uint8_metadata.flag_source_reference_unique.sum()))

# Original notebook cell 10
# One row per source observation, regardless of number of image files.
linked=df_uint8_metadata.loc[df_uint8_metadata.flag_jpeg_metadata_supported]
coverage=linked.groupby('linked_observation_id').agg(metadata_supported_jpeg_count=('filepath','size'),metadata_supported_jpeg_group_count=('standalone_group_id','nunique')).reset_index().rename(columns={'linked_observation_id':'observation_id'})
df_observation_metadata=df_observation_metadata.drop(columns=['metadata_supported_jpeg_count','metadata_supported_jpeg_group_count','flag_has_metadata_supported_jpeg'],errors='ignore').merge(coverage,on='observation_id',how='left',validate='one_to_one')
for c in ['metadata_supported_jpeg_count','metadata_supported_jpeg_group_count']: df_observation_metadata[c]=df_observation_metadata[c].fillna(0).astype(int)
df_observation_metadata['flag_has_metadata_supported_jpeg']=df_observation_metadata.metadata_supported_jpeg_count.gt(0)
df_association_coverage=df_observation_metadata.groupby(['dataset','product_type','polarization_code'],dropna=False).agg(observations=('observation_id','size'),source_files=('image_count','sum'),candidate_jpeg_observations=('flag_has_standalone_candidate','sum'),candidate_jpeg_files=('standalone_image_count','sum'),metadata_supported_jpeg_observations=('flag_has_metadata_supported_jpeg','sum'),metadata_supported_jpeg_files=('metadata_supported_jpeg_count','sum')).reset_index()
df_association_coverage['metadata_supported_observation_pct']=100*df_association_coverage.metadata_supported_jpeg_observations/df_association_coverage.observations
# Report raw class crosswalk and disagreements without automatically remapping targets.
df_filename_ais_crosswalk=df_observation_metadata.groupby(['dataset','product_type','patch_filename_ship_type','ais_ship_type_group','filename_ais_class_status'],dropna=False).size().rename('observation_count').reset_index()
df_ais_mt_crosswalk=df_observation_metadata.groupby(['ais_ship_type_group','mt_elaborated_type'],dropna=False).size().rename('observation_count').reset_index()
# Summarize target availability independently of final taxonomy and quality filters.
TARGET_COLUMNS=['ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m','ais_ship_type_group','mt_elaborated_type']
rows=[]
for (dataset,product),g in df_observation_metadata.groupby(['dataset','product_type']):
    for population,part in [('all_observations',g),('metadata_supported_jpeg_subset',g.loc[g.flag_has_metadata_supported_jpeg])]:
        for target in TARGET_COLUMNS:
            count=int(part[target].notna().sum())
            rows.append(dict(dataset=dataset,product_type=product,population=population,target=target,observations=len(part),available=count,missing=len(part)-count,available_pct=100*count/len(part) if len(part) else None))
        for label,flag in [('ais_length_and_width','flag_ais_geometry_available'),('mt_length_and_width','flag_mt_geometry_available')]:
            count=int(part[flag].eq(True).sum()); rows.append(dict(dataset=dataset,product_type=product,population=population,target=label,observations=len(part),available=count,missing=len(part)-count,available_pct=100*count/len(part) if len(part) else None))
df_association_target_availability=pd.DataFrame(rows)
df_uint8_association_summary=df_uint8_metadata.groupby(['candidate_source_dataset','candidate_product_type','jpeg_metadata_link_status','linked_polarization'],dropna=False).agg(jpeg_count=('filepath','size'),group_count=('standalone_group_id','nunique')).reset_index()
df_source_bounds_summary=df_observation_metadata.groupby(['dataset','product_type','source_raster_center_bounds_status']).size().rename('observation_count').reset_index()
display(df_association_coverage)
display(df_association_target_availability.groupby(['population','target'])[['observations','available','missing']].sum())
display(df_source_bounds_summary)

# Original notebook cell 12
O=df_observation_metadata; I=df_image_metadata; J=df_uint8_metadata; G=df_uint8_group_metadata
checks=[
 ('observation_rows_preserved',len(O),len(df_observations)),
 ('unique_observation_keys',O.observation_id.nunique(),len(df_observations)),
 ('exact_observation_xml_keys',int(df_observation_key_audit.ship_key_status.eq('both').sum()),len(df_observations)),
 ('unmatched_observation_xml_keys',int(df_observation_key_audit.ship_key_status.ne('both').sum()),0),
 ('observation_ship_joins',int(O.ship_metadata_join_status.eq('both').sum()),len(O)),
 ('observation_scene_joins',int(O.scene_metadata_join_status.eq('both').sum()),len(O)),
 ('source_image_rows_preserved',len(I),len(df_images)),
 ('source_image_metadata_joins',int(I.image_metadata_join_status.eq('both').sum()),len(df_images)),
 ('source_unique_file_keys',len(I[['dataset','relative_path']].drop_duplicates()),len(df_images)),
 ('source_image_slots_revalidated',int(df_phase5_slot_audit.flag_slot_recheck_pass.sum()),len(df_images)),
 ('source_slot_anomalies',int((~df_phase5_slot_audit.flag_slot_recheck_pass).sum()),0),
 ('standalone_group_rows_preserved',len(G),len(df_uint8_associations)),
 ('standalone_unique_group_keys',G.standalone_group_id.nunique(),len(df_uint8_associations)),
 ('standalone_jpeg_rows_preserved',len(J),len(df_uint8)),
 ('standalone_unique_file_keys',len(J[['dataset','relative_path']].drop_duplicates()),len(df_uint8)),
 ('standalone_structural_group_links',int(G.flag_group_structural_link.sum()),int(df_uint8_associations.association_status.eq('supported_candidate').sum())),
 ('standalone_structural_file_links',int(J.flag_jpeg_structural_link.sum()),int(df_uint8.association_status.eq('supported_candidate').sum())),
 ('linked_jpeg_metadata_joins',int(J.jpeg_metadata_join_status.eq('both').sum()),int(J.flag_jpeg_metadata_supported.sum())),
 ('linked_jpeg_count_conserved',int(O.metadata_supported_jpeg_count.sum()),int(J.flag_jpeg_metadata_supported.sum())),
 ('unsupported_jpeg_links',int((~J.flag_jpeg_metadata_supported & J.linked_observation_id.notna()).sum()),0),
]
df_phase5_readiness=pd.DataFrame(checks,columns=['check','observed','expected']); df_phase5_readiness['flag_matches_target']=df_phase5_readiness.observed.eq(df_phase5_readiness.expected)
review={
 'standalone_groups_exact_four_integer_match':int(G.phase5_four_integer_status.eq('exact_match').sum()),
 'standalone_groups_four_integer_mismatch':int(G.phase5_four_integer_status.eq('mismatch').sum()),
 'standalone_groups_four_integer_unassessable':int(G.phase5_four_integer_status.eq('unassessable').sum()),
 'standalone_groups_metadata_supported':int(G.flag_group_metadata_supported.sum()),
 'standalone_jpegs_metadata_supported':int(J.flag_jpeg_metadata_supported.sum()),
 'standalone_jpegs_unresolved':int((~J.flag_jpeg_metadata_supported).sum()),
 'standalone_jpegs_candidate_single_pol_inference':int(J.linked_polarization_source.eq('candidate_single_pol_source').sum()),
 'standalone_jpegs_content_verified':0,
 'observations_filename_ais_class_mismatch':int(O.filename_ais_class_status.eq('mismatch').sum()),
 'observations_filename_ais_class_unassessable':int(O.filename_ais_class_status.eq('unassessable').sum()),
 'observations_outside_nominal_source_bounds':int(O.source_raster_center_bounds_status.eq('outside_nominal_bounds').sum()),
 'observations_missing_ais_geometry':int((~O.flag_ais_geometry_available.eq(True)).sum()),
 'observations_missing_mt_geometry':int((~O.flag_mt_geometry_available.eq(True)).sum()),
 'observations_in_cross_dataset_data_take_groups':int(O.flag_cross_dataset_group.sum()),
}
df_phase5_review_metrics=pd.DataFrame(review.items(),columns=['metric','count'])
from opensarship.validation import reference_audit
df_association_reference=reference_audit(_run_config, 'association', review, report_metrics=True)
df_uint8_group_anomalies=G.loc[~G.flag_group_metadata_supported].copy()
df_uint8_file_anomalies=J.loc[~J.flag_jpeg_metadata_supported].copy()
df_observation_class_review=O.loc[O.filename_ais_class_status.ne('match'),['observation_id','dataset','product_type','patch_filename_ship_type','ais_ship_type_code','ais_ship_type_group','mt_elaborated_type','filename_ais_class_status']].copy()
df_phase5_slot_anomalies=df_phase5_slot_audit.loc[~df_phase5_slot_audit.flag_slot_recheck_pass].copy()
display(df_phase5_readiness); display(df_phase5_review_metrics)
print(f'Readiness checks passed: {df_phase5_readiness.flag_matches_target.sum()}/{len(df_phase5_readiness)}')
print('Unresolved standalone groups:',len(df_uint8_group_anomalies))
print('Unresolved standalone JPEGs:',len(df_uint8_file_anomalies))

# Original notebook cell 13
display(
    df_phase5_review_metrics.loc[
        df_phase5_review_metrics["metric"]
        .str.startswith("standalone_")
    ]
)

# Original notebook cell 14
print(
    "Unresolved standalone groups:",
    len(df_uint8_group_anomalies)
)

print(
    "Unresolved standalone JPEGs:",
    len(df_uint8_file_anomalies)
)

# Original notebook cell 16
PRIMARY=['df_observation_metadata','df_image_metadata','df_uint8_group_metadata','df_uint8_metadata']
REPORTS=['df_observation_key_audit','df_phase5_slot_audit','df_phase5_slot_anomalies','df_association_coverage','df_filename_ais_crosswalk','df_ais_mt_crosswalk','df_association_target_availability','df_uint8_association_summary','df_source_bounds_summary','df_phase5_readiness','df_phase5_review_metrics','df_uint8_group_anomalies','df_uint8_file_anomalies','df_observation_class_review']
PHASE5_TABLES={name:globals()[name] for name in PRIMARY+REPORTS}
PHASE5_TABLES["df_association_reference"]=df_association_reference
export_rows=[]
if _run_config.export_csv:
    for name,frame in PHASE5_TABLES.items():
        folder=PHASE5_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports'); folder.mkdir(exist_ok=True)
        path=folder/f'{name}.csv'
        export_df=frame.copy()
        for col in export_df.select_dtypes(include='object').columns:
            export_df[col]=export_df[col].map(lambda v:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,tuple,dict)) else v)
        export_df.to_csv(path,index=False,encoding='utf-8-sig')
        # Read all records without requiring CSV to preserve native datatypes.
        restored_csv=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert restored_csv.shape==frame.shape and list(restored_csv.columns)==list(frame.columns),name
        export_rows.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE5_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),size_bytes=path.stat().st_size,sha256=sha256_file(path)))
        del export_df,restored_csv
checkpoint=dict(phase=5,checkpoint_version='1.0',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE),phase3_checkpoint=str(PHASE3_CHECKPOINT_FILE),phase4_checkpoint=str(PHASE4_CHECKPOINT_FILE),**parent_hashes,structural_ready=bool(df_phase5_readiness.flag_matches_target.all()),standalone_content_verified=False,cross_product_redundancy_verified=False,dataframes=PHASE5_TABLES)
checkpoint_path=PHASE5_OUTPUT_ROOT/'opensarship_association.json.gz'
write_checkpoint(checkpoint,checkpoint_path,compression='gzip')
restored=read_checkpoint(checkpoint_path,compression='gzip')
for name,frame in PHASE5_TABLES.items(): pd.testing.assert_frame_equal(frame,restored['dataframes'][name],check_dtype=True,check_exact=True)
del restored
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=checkpoint_path.name,checkpoint_sha256=sha256_file(checkpoint_path),checkpoint_size_bytes=checkpoint_path.stat().st_size,exports=export_rows,readiness=df_phase5_readiness.to_dict('records'),review_metrics=df_phase5_review_metrics.to_dict('records'),csv_files_validated=len(export_rows),checkpoint_exact_matches=len(PHASE5_TABLES))
with (PHASE5_OUTPUT_ROOT/'export_manifest.json').open('w',encoding='utf-8') as stream: json.dump(manifest,stream,indent=2,ensure_ascii=False)
print(f'Validated CSV exports: {len(export_rows)}; exact checkpoint matches: {len(PHASE5_TABLES)}')
print(f'Compressed checkpoint: {checkpoint_path.stat().st_size/1024**2:.2f} MiB')
print('Output:',PHASE5_OUTPUT_ROOT)
print('Ready for association review' if checkpoint['structural_ready'] else 'Structural validation failed: review reports before advancing')
