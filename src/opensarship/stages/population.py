"""Migrated research stage: population.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_09_Statistical_and_Visual_EDA_v2(1).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path
from datetime import datetime, timezone
from io import BytesIO
import hashlib, json, math
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from PIL import Image
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)
CONFIG = dict(seed=42, min_class_observations=30, min_class_vessel_groups=10,
              min_class_acquisitions=3, top_classes=15, visual_examples_per_class=3,
              visual_classes=8, jpeg_review_examples=6, render_contact_sheets=True,
              figure_dpi=200)

CONFIG.update(_stage_options)

def sha256_file(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''): h.update(block)
    return h.hexdigest()

# Load only needed DataFrames; verify all ancestors without retaining their large inventories.
phase2=read_checkpoint(PHASE2_CHECKPOINT_FILE,compression='gzip')
assert phase2['phase']==2
configuration=phase2['configuration']; OUTPUT_ROOT=Path(configuration['output_root'])
parent_hashes={'phase2_sha256':sha256_file(PHASE2_CHECKPOINT_FILE)}
del phase2
for p in range(3,9):
    path=_run_config.checkpoint(p)
    cp=read_checkpoint(path,compression='gzip')
    assert cp['phase']==p and cp['checkpoint_version']==('1.1' if p==3 else '1.0'), p
    assert all(cp[k]==v for k,v in parent_hashes.items()), f'Phase {p} lineage mismatch'
    ready=cp['dataframes'][f'df_phase{p}_readiness']['flag_matches_target']
    assert len(ready)>0 and ready.notna().all() and ready.eq(True).all(), f'Phase {p} not ready'
    if p>=4: assert cp['structural_ready'], p
    if p==7:
        O=cp['dataframes']['df_compiled']; M=cp['dataframes']['df_compiled_images']
    if p==8:
        assert cp.get('implementation_revision')=='2_signature_dispatch', 'Use image characterization v2'
        C=cp['dataframes']['df_image_characteristics']; G=cp['dataframes']['df_image_geometry']
        P=cp['dataframes']['df_observation_sampling_geometry']; A=cp['dataframes']['df_observation_image_characteristics']
        S=cp['dataframes']['df_image_channel_statistics']; J=cp['dataframes']['df_jpeg_characterization_review']
        previous_radiometry=cp['dataframes']['df_radiometry_summary']
        previous_jpeg_review=cp['dataframes']['df_jpeg_characterization_summary']
    parent_hashes[f'phase{p}_sha256']=sha256_file(path)
    del cp
PHASE9_OUTPUT_ROOT=OUTPUT_ROOT/'population'
for d in ['dataframes','reports','figures']: (PHASE9_OUTPUT_ROOT/d).mkdir(parents=True,exist_ok=True)
assert O.observation_id.is_unique and M.image_id.is_unique and C.image_id.is_unique
assert set(M.image_id)==set(C.image_id)==set(G.image_id)
assert set(O.observation_id)==set(A.observation_id)==set(P.observation_id)==set(M.observation_id)
GROUPS=['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_id']
TARGETS=['ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m']
assert O[GROUPS].notna().all().all()
D=O.copy()
for table,cols in [(A,['patch_width_px','patch_height_px','single_pixel_files','tiny_files','constant_files']), (P,['conditional_ground_range_spacing_m','conditional_head_tail_ground_length_m','conditional_head_tail_abs_error_m'])]:
    D=D.merge(table[['observation_id',*cols]],on='observation_id',validate='one_to_one',how='left')
D['patch_area_px']=D.patch_width_px*D.patch_height_px
D['jpeg_population']=np.where(D.flag_has_metadata_supported_jpeg,'supported JPEG subset','source only')
D['acquisition_year']=pd.to_datetime(D.acquisition_start_utc,utc=True,errors='coerce').dt.year.astype('Int64')

def numeric(s):
    a=pd.to_numeric(s,errors='coerce').to_numpy(dtype=float,na_value=np.nan)
    return pd.Series(np.where(np.isfinite(a),a,np.nan),index=s.index)
def mask(s): return s.fillna(False).astype(bool)
def describe(s):
    x=numeric(s).dropna(); n=len(x)
    out=dict(available=n,missing=len(s)-n)
    out.update({k:float(v) for k,v in (x.agg(['min','max','mean','median','std']).items())})
    for q in [.01,.05,.25,.75,.95,.99]: out[f'p{int(q*100):02d}']=float(x.quantile(q)) if n else np.nan
    return out

def strata(frame):
    yield 'all','All',frame
    for keys in [['dataset'],['product_type'],['dataset','product_type'],['polarization_code'],['jpeg_population']]:
        key=keys[0] if len(keys)==1 else keys
        for values,g in frame.groupby(key,dropna=False,observed=True):
            yield '+'.join(keys),' | '.join(map(str,values if isinstance(values,tuple) else (values,))),g

plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'figure.dpi':110,'savefig.bbox':'tight'})
figure_rows=[]
def savefig(fig,name,description):
    for ext in ['png','pdf']:
        path=PHASE9_OUTPUT_ROOT/'figures'/f'{name}.{ext}'
        fig.savefig(path,dpi=CONFIG['figure_dpi'],facecolor='white')
        figure_rows.append(dict(figure=name,description=description,relative_filepath=path.relative_to(PHASE9_OUTPUT_ROOT).as_posix(),sha256=sha256_file(path)))
    plt.close(fig)
print('Checkpoint lineage verified.')
print(f'Observations: {len(D):,}')
print(f'Physical files: {len(M):,}')

# Original notebook cell 4
FAMILIES = {
    'Cargo': ['Aggregates Carrier','Bulk Carrier','Bulker','Cargo','Cargo - Hazard A (Major)','Cargo - Hazard B','Cargo - Hazard C (Minor)','Cargo - Hazard D (Recognizable)','Cargo Barge','Cargo/Containership','Cement Carrier','Container Ship','Deck Cargo Ship','General Cargo','Heavy Lift Vessel','Heavy Load Carrier','Inland, Motor Freighter','Limestone Carrier','Livestock Carrier','Obo Carrier','Ore Carrier','Reefer','Ro-Ro Cargo','Self Discharging Bulk Carrier','Timber Carrier','Vehicles Carrier','Wood Chips Carrier'],
    'Tanker': ['Asphalt/Bitumen Tanker','Bunkering Tanker','Chemical Tanker','Crude Oil Tanker','Fruit Juice Tanker','LNG Tanker','LPG Tanker','LPG/Chemical Tanker','Oil Products Tanker','Oil/Chemical Tanker','Tanker','Tanker - Hazard A (Major)','Tanker - Hazard B','Tanker - Hazard C (Minor)','Tanker - Hazard D (Recognizable)'],
    'Fishing': ['Fishing','Fishing Vessel','Trawler'],
    'Passenger': ['Passenger','Passengers Ship','Ro-Ro/Passenger Ship'],
    'Tug': ['Tug','Pusher Tug','Tug/Ice Breaker'],
    'Dredging': ['Dredger','Hopper Dredger','Motor Hopper','Suction Dredger','Trailing Suction Dredger','Trailing Suction Hopper Dredger'],
    'Offshore/service': ['Accommodation Vessel','Cable Layer','Dive Vessel','Multi Purpose Offshore Vessel','Offshore Supply Ship','Pipe Layer','Pipelay Crane Vessel','Supply Vessel','Waste Disposal Vessel','Work Vessel'],
    'Safety/public service': ['Anti-Pollution','Fire Fighting Vessel','Law Enforce','Patrol Vessel','Pilot Ship','Pilot Vessel','Salvage/Rescue Vessel','Standby Safety Vessel'],
    'Research/training': ['Fishery Research Vessel','Research/Survey Vessel','Training Ship'],
    'Recreational/sailing': ['Pleasure Craft','Sailing Vessel','Yacht'],
    'Other vessel': ['High Speed Craft','Landing Craft','Port Tender','Wing In Grnd','Fish Carrier'],
}
GENERIC={'Cargo','Tanker','Fishing','Passenger','Other','Local Vessel','Inland, Unknown','Special Craft','Reserved'}
NON_VESSEL={'Beacon, Cardinal W','Beacon, Port Hand','Isolated Danger','Leading Light Rear','SAR Aircraft','Platform'}
AMBIGUOUS={'Cabu Carrier','Hopper Barge','Drilling Jack Up','Tug/Supply Vessel','Local Vessel','Inland, Unknown','Other','Reserved','Special Craft'}
# Explicit synonym proposals only; preserve each original label separately.
ALIASES={'Bulker':'Bulk Carrier','Pilot Ship':'Pilot Vessel'}
family_lookup={label:family for family,labels in FAMILIES.items() for label in labels}
assert len(family_lookup)==sum(map(len,FAMILIES.values()))
rows=[]
for label in sorted(D.mt_elaborated_type.dropna().astype(str).unique()):
    family=family_lookup.get(label,pd.NA)
    if label in NON_VESSEL: status='non_vessel_or_fixed_structure'; family=pd.NA
    elif label in AMBIGUOUS: status='ambiguous_or_unspecified'; family=pd.NA
    elif pd.isna(family): status='unmapped_review'
    elif label in GENERIC or label.startswith(('Cargo - Hazard','Tanker - Hazard')): status='coarse_or_hazard_label'
    else: status='specific_label'
    subtype=ALIASES.get(label,label) if status=='specific_label' else pd.NA
    rows.append(dict(mt_elaborated_type=label,proposed_family=family,proposed_subtype=subtype,taxonomy_status=status,flag_alias_proposed=label in ALIASES,review_status='provisional'))
df_mt_taxonomy=pd.DataFrame(rows,columns=['mt_elaborated_type','proposed_family','proposed_subtype','taxonomy_status','flag_alias_proposed','review_status'])
df_mt_taxonomy['mt_elaborated_type']=df_mt_taxonomy['mt_elaborated_type'].astype(D.mt_elaborated_type.dtype)
D=D.merge(df_mt_taxonomy,on='mt_elaborated_type',how='left',validate='many_to_one')
D['taxonomy_status']=D.taxonomy_status.fillna('missing_label')
# Keep all observations, including those with unassessable label agreement.
CLASS_FIELDS={'ais_ship_type_group':'flag_task_ais_class_candidate','mt_elaborated_type':'flag_task_mt_class_candidate','proposed_family':'flag_task_mt_class_candidate','proposed_subtype':'flag_task_mt_class_candidate'}
rows=[]
for field,eligible in CLASS_FIELDS.items():
    for st,sv,g in strata(D):
        for label,k in g.groupby(field,dropna=False,observed=True):
            e=k.loc[mask(k[eligible]) & k[field].notna()]
            n=len(e); vessels=e.vessel_candidate_group_id.nunique(); acquisitions=e.split_group_acquisition_id.nunique()
            rows.append(dict(label_field=field,stratum=st,population=sv,label=label,observations=len(k),candidate_observations=n,
                             candidate_canonical_groups=e.canonical_observation_id.nunique(),candidate_vessel_groups=vessels,
                             candidate_acquisitions=acquisitions,candidate_strict_groups=e.split_group_id.nunique(),
                             largest_vessel_fraction=e.vessel_candidate_group_id.value_counts().max()/n if n else np.nan,
                             largest_acquisition_fraction=e.split_group_acquisition_id.value_counts().max()/n if n else np.nan,
                             flag_screening_support=n>=CONFIG['min_class_observations'] and vessels>=CONFIG['min_class_vessel_groups'] and acquisitions>=CONFIG['min_class_acquisitions']))
df_phase9_class_support=pd.DataFrame(rows)
df_taxonomy_crosswalk=D.groupby(['ais_ship_type_group','mt_elaborated_type','proposed_family','taxonomy_status'],dropna=False,observed=True).agg(observations=('observation_id','size'),canonical_groups=('canonical_observation_id','nunique'),vessel_groups=('vessel_candidate_group_id','nunique')).reset_index()
# Aliases can point to generic categories; never promote a generic category to fine-grained truth.
display(df_mt_taxonomy)
display(df_phase9_class_support.query("stratum == 'all'").sort_values(['label_field','observations'],ascending=[True,False]).head(30))

# Original notebook cell 6
rows=[]; task_rows=[]
flags=[c for c in O.columns if c.startswith('flag_task_') and c.endswith('_candidate')]
for st,sv,g in strata(D):
    rows.append(dict(stratum=st,population=sv,observations=len(g),scenes=g.scene_id.nunique(),canonical_groups=g.canonical_observation_id.nunique(),vessel_groups=g.vessel_candidate_group_id.nunique(),acquisitions=g.split_group_acquisition_id.nunique(),strict_groups=g.split_group_id.nunique(),jpeg_observations=int(mask(g.flag_has_metadata_supported_jpeg).sum()),identity_conflict_observations=int(mask(g.flag_identity_conflict).sum()),single_pixel_patch_observations=int((g.patch_area_px==1).sum())))
    for f in flags:
        available=f.replace('flag_task_','flag_target_').replace('_candidate','_available')
        e=g.loc[mask(g[f])]; a=int(mask(g[available]).sum())
        task_rows.append(dict(stratum=st,population=sv,task=f[10:-10],observations=len(g),available=a,candidates=len(e),candidate_fraction=len(e)/len(g),canonical_groups=e.canonical_observation_id.nunique(),vessel_groups=e.vessel_candidate_group_id.nunique(),acquisitions=e.split_group_acquisition_id.nunique()))
df_population_summary=pd.DataFrame(rows); df_phase9_task_support=pd.DataFrame(task_rows)
fig,axes=plt.subplots(1,2,figsize=(12,6),layout='constrained')
for ax,field,title in zip(axes,['ais_ship_type_group','mt_elaborated_type'],['AIS broad labels','MarineTraffic elaborated labels']):
    counts=D[field].fillna('(missing)').value_counts().head(CONFIG['top_classes']).sort_values()
    ax.barh(counts.index.astype(str),counts.values); ax.set_xlabel('Product-specific observations'); ax.set_title(title)
savefig(fig,'01_class_distributions','Most prevalent original labels, including missing where applicable')
fig,ax=plt.subplots(figsize=(10,5),layout='constrained')
t=df_phase9_task_support.query("stratum == 'jpeg_population'").pivot(index='task',columns='population',values='candidate_fraction')
t.plot.barh(ax=ax); ax.set_xlim(0,1); ax.set_xlabel('Provisional candidate fraction'); ax.set_ylabel(''); ax.set_title('Selection effects: JPEG subset versus source-only observations')
savefig(fig,'02_target_availability','Candidate fractions for disjoint JPEG-supported and source-only populations')
display(df_population_summary); display(df_phase9_task_support.query("stratum == 'all'"))

# Original notebook cell 8
rows=[]; pairs=[]
PAIR_FIELDS=[('ais_length_m','mt_length_overall_m'),('ais_width_m','mt_breadth_extreme_m'),('sar_manual_length_m','ais_length_m'),('sar_manual_length_m','mt_length_overall_m')]
for st,sv,g in strata(D):
    for target in TARGETS:
        rows.append(dict(stratum=st,population=sv,target=target,observations=len(g),**describe(g[target])))
    for a,b in PAIR_FIELDS:
        x=numeric(g[a]); y=numeric(g[b]); valid=x.notna()&y.notna(); x=x[valid]; y=y[valid]; diff=x-y
        pairs.append(dict(stratum=st,population=sv,measurement_a=a,measurement_b=b,paired_n=len(x),mean_signed_difference_m=diff.mean(),median_signed_difference_m=diff.median(),mae_m=diff.abs().mean(),rmse_m=np.sqrt((diff**2).mean()),median_absolute_difference_m=diff.abs().median(),p95_absolute_difference_m=diff.abs().quantile(.95),pearson=x.corr(y) if len(x)>1 and x.nunique()>1 and y.nunique()>1 else np.nan))
df_physical_target_summary=pd.DataFrame(rows); df_annotation_agreement=pd.DataFrame(pairs)
# Preserve class-specific geometry using the source labels, without treating rare classes as sufficient training populations.
rows=[]
for field in CLASS_FIELDS:
    for label,g in D.groupby(field,dropna=False,observed=True):
        for target in TARGETS: rows.append(dict(label_field=field,label=label,target=target,**describe(g[target])))
df_class_geometry_summary=pd.DataFrame(rows)
# Figure order only: length measurements in the top row, width/breadth below.
DISTRIBUTION_PLOT_TARGETS = [
    'ais_length_m', 'mt_length_overall_m', 'sar_manual_length_m',
    'ais_width_m', 'mt_breadth_extreme_m',
]
# Remove previous manifest entries when this cell is rerun in the same kernel.
figure_rows[:] = [r for r in figure_rows if r['figure'] not in {
    '03_physical_target_distributions', '04_annotation_agreement'}]
fig,axs=plt.subplots(2,3,figsize=(13,7),layout='constrained')
for ax,target in zip(axs.flat,DISTRIBUTION_PLOT_TARGETS):
    for typ,g in D.groupby('product_type'):
        x=numeric(g[target]).dropna(); ax.hist(x,bins=40,histtype='step',density=True,label=f'{typ} (n={len(x):,})') if len(x) else None
    ax.set_title(target.replace('_',' ')); ax.set_xlabel('Meters'); ax.set_ylabel('Density'); ax.legend(fontsize=8)
axs.flat[-1].axis('off'); savefig(fig,'03_physical_target_distributions','Native physical annotation distributions, separated by product')
fig,axs=plt.subplots(2,2,figsize=(10,9),layout='constrained')
for ax,(a,b) in zip(axs.flat,PAIR_FIELDS):
    x=numeric(D[a]); y=numeric(D[b]); valid=x.notna()&y.notna(); x=x[valid]; y=y[valid]
    if len(x):
        hb=ax.hexbin(x,y,gridsize=50,mincnt=1,bins='log'); lo=min(x.min(),y.min()); hi=max(x.max(),y.max()); ax.plot([lo,hi],[lo,hi],ls='--',color='gray'); fig.colorbar(hb,ax=ax,label='Count (log color scale)')
    ax.set_xlabel(a+' (m)'); ax.set_ylabel(b+' (m)'); ax.set_title(f'Paired n={len(x):,}')
savefig(fig,'04_annotation_agreement','Paired measurements and identity line; annotation agreement, not model error')
display(df_annotation_agreement.query("stratum == 'all'"))

# Original notebook cell 10
keys=['source_dataset','product_type','image_representation','resolved_polarization']
rows=[]
for values,g in C.groupby(keys,dropna=False,observed=True):
    row=dict(zip(keys,values)); row.update(files=len(g),observations=g.observation_id.nunique(),single_pixel=int(mask(g.flag_single_pixel).sum()),tiny=int(mask(g.flag_tiny_image).sum()),constant=int(mask(g.flag_all_channels_constant).sum()),non_square=int(mask(g.flag_non_square).sum()),low_information=int(mask(g.flag_gray_low_information).sum()),nonfinite_files=int(g.nonfinite_value_count.gt(0).sum()))
    for metric in ['image_width_px','image_height_px','image_area_px','image_aspect_ratio','native_gray_std']:
        row.update({f'{metric}_{k}':v for k,v in describe(g[metric]).items()})
    rows.append(row)
df_phase9_image_summary=pd.DataFrame(rows)
rows=[]
for st,sv,g in strata(D):
    for field in ['range_pixel_spacing_m','azimuth_pixel_spacing_m','sar_incidence_angle_deg','conditional_ground_range_spacing_m','match_distance_error_m','derived_ais_sar_time_offset_sec']:
        rows.append(dict(stratum=st,population=sv,metric=field,**describe(g[field])))
df_sensor_summary=pd.DataFrame(rows)
# Explicitly preserve representation-specific image characterization radiometric summaries.
df_phase9_radiometry=previous_radiometry.copy()
df_phase9_jpeg_review=previous_jpeg_review.copy()
df_jpeg_similarity_summary=M.loc[M.image_representation.eq('Standalone_Uint8')].groupby(['source_dataset','product_type','resolved_polarization','content_status'],dropna=False,observed=True).agg(files=('image_id','size'),observations=('observation_id','nunique'),median_nmae=('normalized_mae','median'),median_pearson=('pearson_r','median')).reset_index()
fig,axs=plt.subplots(1,2,figsize=(12,5),layout='constrained')
for typ,g in D.groupby('product_type'):
    x=numeric(g.patch_width_px).dropna(); axs[0].hist(x,bins=45,histtype='step',label=typ)
    x=numeric(g.sar_incidence_angle_deg).dropna(); axs[1].hist(x,bins=35,histtype='step',label=typ)
for ax,label in zip(axs,['Native Patch width (pixels)','SAR incidence angle (degrees)']): ax.set_xlabel(label); ax.set_ylabel('Observations'); ax.legend()
savefig(fig,'05_native_geometry','Native chip width and observation-specific incidence angle')
fig,ax=plt.subplots(figsize=(10,5),layout='constrained')
t=df_jpeg_similarity_summary.groupby(['product_type','content_status']).files.sum().unstack(fill_value=0); t.div(t.sum(axis=1),axis=0).plot.bar(stacked=True,ax=ax); ax.set_ylabel('Fraction of JPEG files'); ax.set_xlabel(''); ax.legend(loc='center left',bbox_to_anchor=(1,0.5),fontsize=8)
savefig(fig,'06_jpeg_similarity','Representation similarity outcomes by product type')
display(df_jpeg_similarity_summary)

# Original notebook cell 12
D['conditional_chip_ground_width_m']=D.patch_width_px*D.conditional_ground_range_spacing_m
D['conditional_chip_azimuth_height_m']=D.patch_height_px*D.azimuth_pixel_spacing_m
predictors=['patch_width_px','patch_height_px','patch_area_px','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m']
rows=[]
for st,sv,g in strata(D):
    for x in predictors:
        for y in TARGETS:
            xx=numeric(g[x]); yy=numeric(g[y]); valid=xx.notna()&yy.notna(); xx=xx[valid]; yy=yy[valid]; ok=len(xx)>1 and xx.nunique()>1 and yy.nunique()>1
            rows.append(dict(stratum=st,population=sv,predictor=x,target=y,paired_n=len(xx),pearson=xx.corr(yy) if ok else np.nan,spearman=xx.rank().corr(yy.rank()) if ok else np.nan))
df_crop_predictive_information=pd.DataFrame(rows)
df_regression_baseline_plan=pd.DataFrame([
    ('constant_median','No per-sample features; training median','Fit on training only; MAE reference'),
    ('native_geometry','Native width, height, area','Fit simple linear/ridge or other prespecified model on training only'),
    ('sensor_aware_geometry','Native dimensions, range/azimuth spacing, incidence angle, product type','Conditional ground projection; fit on training only'),
    ('vision_only','SAR pixels, standardized preprocessing','No filename, target metadata or annotation-derived features'),
    ('vision_sensor','SAR pixels plus explicitly selected sensor metadata','Compare with geometry and vision-only on identical held-out observations')],columns=['baseline','inputs','evaluation_policy'])
fig,axs=plt.subplots(1,2,figsize=(11,4.5),layout='constrained')
for ax,(typ,g) in zip(axs,sorted(D.groupby('product_type'))):
    x=numeric(g.patch_width_px); y=numeric(g.ais_length_m); valid=x.notna()&y.notna()
    if valid.any(): hb=ax.hexbin(x[valid],y[valid],mincnt=1,gridsize=45,bins='log'); fig.colorbar(hb,ax=ax,label='Count (log color scale)')
    ax.set_title(typ); ax.set_xlabel('Native Patch width (pixels)'); ax.set_ylabel('AIS length (m)')
savefig(fig,'07_crop_size_predictive_information','Descriptive relation of chip size and AIS length; no fitted performance claims')
display(df_crop_predictive_information.query("stratum == 'product_type' and target == 'ais_length_m'")); display(df_regression_baseline_plan)

# Original notebook cell 14
# Remove previous contact-sheet manifest entries when this cell is rerun.
figure_rows[:] = [r for r in figure_rows if r['figure'] not in {
    '08_class_contact_sheet', '09_jpeg_tiff_contact_sheet'}]
visual_rows=[]
lookup=M.set_index('image_id',drop=False)
def show_image(ax,row,caption,purpose):
    rec=dict(purpose=purpose,image_id=row.image_id,observation_id=row.observation_id,status='ok',error=None)
    try:
        raw=Path(row.filepath).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=row.file_sha256: raise ValueError('source hash mismatch')
        with Image.open(BytesIO(raw)) as im:
            im.load(); a=np.asarray(im.convert('RGB' if row.image_representation=='Patch_RGB' else 'L'))
        ax.imshow(a,cmap='gray',vmin=0,vmax=255,interpolation='nearest'); ax.set_title(caption,fontsize=8)
        ax.set_xticks([]); ax.set_yticks([])
        for spine in ax.spines.values(): spine.set_visible(True); spine.set_color('0.6')
    except Exception as e:
        rec.update(status='failed',error=f'{type(e).__name__}: {e}'); ax.text(.5,.5,'Unavailable',ha='center'); ax.axis('off')
    visual_rows.append(rec)
if CONFIG['render_contact_sheets']:
    # Prefer TIFF grayscale visual inputs; choose only one polarization for each displayed observation.
    # compiled dataset and image characterization can share quality flag names. Use image characterization as the
    # authoritative source here, with explicit names to avoid merge suffixes.
    quality = C[['image_id','flag_single_pixel','flag_gray_low_information']].rename(columns={
        'flag_single_pixel':'phase8_single_pixel',
        'flag_gray_low_information':'phase8_gray_low_information',
    })
    candidates = M.loc[M.image_representation.eq('Patch_Uint8')].merge(
        quality, on='image_id', validate='one_to_one', how='left', indicator=True)
    assert candidates['_merge'].eq('both').all(), 'Missing image characterization image characterization'
    candidates = candidates.drop(columns='_merge')
    candidates=candidates.loc[~mask(candidates.phase8_single_pixel)&~mask(candidates.phase8_gray_low_information)].copy()
    candidates=candidates.merge(D[['observation_id','proposed_subtype']],on='observation_id',validate='many_to_one')
    candidates=candidates.loc[candidates.proposed_subtype.notna() & mask(candidates.flag_task_mt_class_candidate)]
    counts=candidates.groupby('proposed_subtype').observation_id.nunique().sort_values(ascending=False).head(CONFIG['visual_classes'])
    k=CONFIG['visual_examples_per_class']
    if len(counts):
        fig,axes=plt.subplots(len(counts),k,squeeze=False,figsize=(3*k,2.25*len(counts)),layout='constrained')
        for i,label in enumerate(counts.index):
            g=candidates.loc[candidates.proposed_subtype.eq(label)].sort_values('image_id').sample(frac=1,random_state=CONFIG['seed']).drop_duplicates('vessel_candidate_group_id').head(k)
            for j,ax in enumerate(axes[i]):
                if j>=len(g): ax.axis('off'); continue
                r=g.iloc[j]; show_image(ax,r,f'{label} | {r.product_type} {r.resolved_polarization}\n{r.source_dataset}', 'class_examples')
        savefig(fig,'08_class_contact_sheet','Deterministic examples from proposed fine-grained classes; candidate-vessel diversified')
    jpeg=M.loc[M.image_representation.eq('Standalone_Uint8')].copy()
    # Sample both supported and review outcomes, stratified by product and status.
    picked=[]
    for _,g in jpeg.groupby(['product_type','flag_content_supported_native'],dropna=False):
        picked.append(g.sort_values('image_id').sample(n=min(len(g),CONFIG['jpeg_review_examples']),random_state=CONFIG['seed']))
    if picked:
        pair=pd.concat(picked,ignore_index=True)
        fig,axes=plt.subplots(len(pair),2,squeeze=False,figsize=(7,2.1*len(pair)),layout='constrained')
        for i,r in enumerate(pair.itertuples(index=False)):
            src=lookup.loc[r.source_image_id]
            show_image(axes[i,0],src,f'TIFF | {r.product_type} {r.resolved_polarization}','jpeg_source_pair')
            show_image(axes[i,1],r,f'JPEG | {r.content_status}','jpeg_source_pair')
        savefig(fig,'09_jpeg_tiff_contact_sheet','Matched source TIFF and JPEG visual comparison, stratified by product and status')
df_visual_sample_audit=pd.DataFrame(visual_rows,columns=['purpose','image_id','observation_id','status','error'])
print('Contact sheets enabled:',CONFIG['render_contact_sheets'])
print('Files displayed:',len(df_visual_sample_audit))
print('Contact sheet failures:',int(df_visual_sample_audit.status.eq('failed').sum()))

# Original notebook cell 16
# Small keyed extension for benchmark; original compiled dataset compiled remains authoritative.
extra=['proposed_family','proposed_subtype','taxonomy_status','flag_alias_proposed','review_status','patch_width_px','patch_height_px','patch_area_px','single_pixel_files','tiny_files','constant_files','conditional_ground_range_spacing_m','conditional_head_tail_ground_length_m','conditional_head_tail_abs_error_m','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m','jpeg_population','acquisition_year']
df_phase9_observation_eda=D[['observation_id',*extra]].copy()
checks=[]
def check(name,observed,expected): checks.append(dict(check=name,observed=int(observed),expected=int(expected),flag_matches_target=bool(observed==expected)))
check('observation_rows',len(D),len(O)); check('unique_observations',D.observation_id.nunique(),len(O)); check('observation_key_coverage',len(set(D.observation_id)&set(O.observation_id)),len(O))
# Use exact dtype/value comparison for all inherited columns, not just row counts.
try:
    pd.testing.assert_frame_equal(O.reset_index(drop=True),D[O.columns].reset_index(drop=True),check_exact=True,check_dtype=True); unchanged=True
except AssertionError: unchanged=False
check('original_compiled_preserved',unchanged,True)
check('image_characterization_coverage',len(set(C.image_id)&set(M.image_id)),len(M))
check('taxonomy_unique_labels',df_mt_taxonomy.mt_elaborated_type.nunique(),len(df_mt_taxonomy))
check('taxonomy_original_label_coverage',int(D.loc[D.mt_elaborated_type.notna(),'taxonomy_status'].ne('missing_label').sum()),int(D.mt_elaborated_type.notna().sum()))
check('taxonomy_crosswalk_conservation',df_taxonomy_crosswalk.observations.sum(),len(O))
check('all_population_count',df_population_summary.loc[df_population_summary.stratum.eq('all'),'observations'].sum(),len(O))
check('image_summary_conservation',df_phase9_image_summary.files.sum(),len(M))
check('jpeg_summary_conservation',df_jpeg_similarity_summary.files.sum(),int(M.image_representation.eq('Standalone_Uint8').sum()))
check('target_summary_full_population',df_physical_target_summary.loc[df_physical_target_summary.stratum.eq('all'),'observations'].sum(),len(O)*len(TARGETS))
check('candidate_counts_not_exceed_available',int((df_phase9_task_support.candidates>df_phase9_task_support.available).sum()),0)
check('all_group_ids_retained',int(D[GROUPS].notna().all(axis=1).sum()),len(O))
check('visual_sample_failures',int(df_visual_sample_audit.status.eq('failed').sum()),0)
df_phase9_readiness=pd.DataFrame(checks)
metrics={'observations':len(D),'physical_files':len(M),'original_mt_labels':D.mt_elaborated_type.nunique(),'proposed_families':D.proposed_family.nunique(),'proposed_subtypes':D.proposed_subtype.nunique(),'unmapped_review_observations':int(D.taxonomy_status.eq('unmapped_review').sum()),'non_vessel_or_fixed_structure_observations':int(D.taxonomy_status.eq('non_vessel_or_fixed_structure').sum()),'ambiguous_or_unspecified_observations':int(D.taxonomy_status.eq('ambiguous_or_unspecified').sum()),'missing_mt_label_observations':int(D.taxonomy_status.eq('missing_label').sum()),'single_pixel_patch_observations':int(D.patch_area_px.eq(1).sum()),'strict_split_groups':D.split_group_id.nunique(),'visual_sample_enabled':int(CONFIG['render_contact_sheets']),'visual_sample_failures':int(df_visual_sample_audit.status.eq('failed').sum())}
df_phase9_review_metrics=pd.DataFrame(list(metrics.items()),columns=['metric','value'])
from opensarship.validation import reference_audit
df_population_reference=reference_audit(_run_config, 'population', metrics, report_metrics=True)
df_phase9_figure_manifest=pd.DataFrame(figure_rows,columns=['figure','description','relative_filepath','sha256'])
display(df_phase9_readiness); display(df_phase9_review_metrics)

# Original notebook cell 18
PRIMARY=['df_phase9_observation_eda','df_mt_taxonomy']
REPORTS=['df_phase9_class_support','df_taxonomy_crosswalk','df_population_summary','df_phase9_task_support','df_physical_target_summary','df_annotation_agreement','df_class_geometry_summary','df_phase9_image_summary','df_sensor_summary','df_phase9_radiometry','df_phase9_jpeg_review','df_jpeg_similarity_summary','df_crop_predictive_information','df_regression_baseline_plan','df_visual_sample_audit','df_phase9_readiness','df_phase9_review_metrics','df_phase9_figure_manifest']
PHASE9_TABLES={name:globals()[name] for name in PRIMARY+REPORTS}
PHASE9_TABLES["df_population_reference"]=df_population_reference
exports=[]
if _run_config.export_csv:
    for name,frame in PHASE9_TABLES.items():
        path=PHASE9_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports')/f'{name}.csv'
        frame.to_csv(path,index=False,encoding='utf-8-sig')
        back=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert back.shape==frame.shape and list(back.columns)==list(frame.columns),name
        exports.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE9_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),sha256=sha256_file(path)))
checkpoint=dict(phase=9,checkpoint_version='1.0',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,eda_config=CONFIG,**parent_hashes,structural_ready=bool(df_phase9_readiness.flag_matches_target.all()),taxonomy_finalized=False,split_assigned=False,dataframes=PHASE9_TABLES)
path=PHASE9_OUTPUT_ROOT/'opensarship_population.json.gz'
write_checkpoint(checkpoint,path,compression='gzip')
back=read_checkpoint(path,compression='gzip')
for name,frame in PHASE9_TABLES.items(): pd.testing.assert_frame_equal(frame,back['dataframes'][name],check_exact=True,check_dtype=True)
del back
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=path.name,checkpoint_sha256=sha256_file(path),exports=exports,figure_files=len(figure_rows),csv_files_validated=len(exports),checkpoint_exact_matches=len(PHASE9_TABLES))
(PHASE9_OUTPUT_ROOT/'export_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
print('Validated CSV exports:',len(exports),'| Exact checkpoint matches:',len(PHASE9_TABLES),'| Figure files:',len(figure_rows))

