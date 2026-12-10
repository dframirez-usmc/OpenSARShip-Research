"""Migrated research stage: benchmark.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_10_Experimental_Dataset_Assembly_v2(2).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 3
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, gc
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix
import scipy
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)
CONFIG=dict(seed=42, test_observations=1212, solver_time_limit_sec=1000.,
    require_test_identity=True, require_test_grayscale=True,
    quality_length_agreement_m=2., quality_width_agreement_m=1., min_class_observations=30, min_class_vessel_groups=10,
    min_class_acquisitions=3, min_image_area=16, exclude_gray_low_information=True,
    exclude_constant_images=True, exclude_single_pixel_observation=True,
    mt_length_review_above_m=500., mt_width_review_above_m=100.,
    exclude_review_regression_targets=False, 
    few_shot_k=[1,2,4,8,16,32], few_shot_seeds=[42,43,44],
    few_shot_representation='Patch_Uint8', few_shot_polarization='VV',
    few_shot_task='mt_subtype_supported', ridge_alpha=1., figure_dpi=200)
# Optional exact-label overrides: task -> list of labels. Empty dict uses screening policy.
CONFIG.update(_stage_options)
CLASS_ALLOWLIST=dict(_run_config.class_allowlist)
SPLITS=['train','test']
assert isinstance(CONFIG['test_observations'],int) and CONFIG['test_observations']>0
assert CONFIG['solver_time_limit_sec']>0
assert CONFIG['ridge_alpha']>0 and min(CONFIG['few_shot_k'])>0

def sha256_file(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''): h.update(block)
    return h.hexdigest()
def require_key(d,key):
    key=[key] if isinstance(key,str) else key
    assert not d[key].isna().any().any() and not d.duplicated(key).any(), key
def mask(s): return s.fillna(False).astype(bool)
def numeric(s):
    a=pd.to_numeric(s,errors='coerce').to_numpy(dtype=float,na_value=np.nan)
    return pd.Series(np.where(np.isfinite(a),a,np.nan),index=s.index)
def stable_id(prefix,values):
    return prefix+'|'+hashlib.sha256(json.dumps(sorted(map(str,values)),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
# Checkpoints are local, non-executable JSON artifacts.
cp=read_checkpoint(PHASE2_CHECKPOINT_FILE,compression='gzip'); assert cp['phase']==2
configuration=cp['configuration']; OUTPUT_ROOT=Path(configuration['output_root'])
parent_hashes={'phase2_sha256':sha256_file(PHASE2_CHECKPOINT_FILE)}; del cp
for p in range(3,10):
    path=_run_config.checkpoint(p)
    cp=read_checkpoint(path,compression='gzip')
    assert cp['phase']==p and cp['checkpoint_version']==('1.1' if p==3 else '1.0'),p
    assert all(cp[k]==v for k,v in parent_hashes.items()),f'Phase {p} lineage mismatch'
    ready=cp['dataframes'][f'df_phase{p}_readiness']['flag_matches_target']
    assert len(ready)>0 and ready.notna().all() and ready.eq(True).all(),f'Phase {p} not ready'
    if p>=4: assert cp['structural_ready'],p
    if p==6: E=cp['dataframes']['df_split_constraint_edges'].copy()
    if p==7: O=cp['dataframes']['df_compiled']; M=cp['dataframes']['df_compiled_images']
    if p==8:
        assert cp.get('implementation_revision')=='2_signature_dispatch','Use image characterization v2'
        C=cp['dataframes']['df_image_characteristics']
        exclusions=cp['dataframes']['df_image_research_eligibility']
    if p==9:
        X=cp['dataframes']['df_phase9_observation_eda']; T=cp['dataframes']['df_mt_taxonomy']; prior_class=cp['dataframes']['df_phase9_class_support']
    parent_hashes[f'phase{p}_sha256']=sha256_file(path); del cp; gc.collect()
PHASE10_OUTPUT_ROOT=_run_config.checkpoint(10).parent
# Existing v1 outputs are superseded by v2. The static split lock prevents accidental reallocation.
for d in ['dataframes','reports','figures']: (PHASE10_OUTPUT_ROOT/d).mkdir(parents=True,exist_ok=True)
for d,k in [(O,'observation_id'),(X,'observation_id'),(M,'image_id'),(C,'image_id')]: require_key(d,k)
assert set(O.observation_id)==set(X.observation_id)==set(M.observation_id)
assert set(M.image_id)==set(C.image_id)
assert not (set(O.columns)&set(X.columns)-{'observation_id'}), 'Unexpected population analysis overlap'
D=O.merge(X,on='observation_id',validate='one_to_one').sort_values('observation_id').reset_index(drop=True)
GROUPS=['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_vessel_id','split_group_id']
assert D[GROUPS].notna().all().all()
assert set(E.observation_id_a).union(E.observation_id_b)<=set(D.observation_id)
print('Checkpoint lineage verified.')
print(f'Observations: {len(D):,}')
print(f'Physical files: {len(M):,}')

# Original notebook cell 5
# These policies are task-specific; never alter the original targets or taxonomy.
REG={'ais_length':'ais_length_m','ais_width':'ais_width_m','mt_length':'mt_length_overall_m','mt_width':'mt_width_extreme_m','sar_manual_length':'sar_manual_length_m'}
CLASS={'ais_class':('ais_ship_type_group','flag_task_ais_class_candidate'),
       'mt_original':('mt_elaborated_type','flag_task_mt_class_candidate'),
       'mt_family':('proposed_family','flag_task_mt_class_candidate'),
       'mt_subtype':('proposed_subtype','flag_task_mt_class_candidate')}
D['flag_experiment_observation_usable']=True
if CONFIG['exclude_single_pixel_observation']: D['flag_experiment_observation_usable']=numeric(D.patch_area_px).gt(1)
# Preserve the full constraint graph and audit catalog; omitted observations are
# never TEST candidates or eligible for research tasks. Export removes them.
omission_images=set()
D['flag_observation_omitted']=False
D['flag_identity_label_review']=False
if CONFIG.get('omissions_manifest_sha256'):
    from opensarship.omitted_observations import load_omissions
    omission_dir,omission_obs,omission_im=load_omissions(_run_config.code_root,_run_config)
    assert sha256_file(omission_dir/'manifest.json')==CONFIG['omissions_manifest_sha256']
    assert set(omission_obs.observation_id)==set(D.observation_id) and set(omission_im.image_id)==set(M.image_id)
    D['flag_observation_omitted']=D.observation_id.isin(omission_obs.loc[omission_obs.flag_observation_omitted,'observation_id'])
    D['flag_experiment_observation_usable'] &= ~D.flag_observation_omitted
    if 'flag_identity_label_review' in omission_obs:
        D['flag_identity_label_review']=D.observation_id.isin(omission_obs.loc[omission_obs.flag_identity_label_review,'observation_id'])
    omission_images=set(omission_im.loc[omission_im.flag_image_omitted,'image_id'])
D['flag_review_mt_length']=numeric(D.mt_length_overall_m).gt(CONFIG['mt_length_review_above_m'])
D['flag_review_mt_width']=numeric(D.mt_width_extreme_m).gt(CONFIG['mt_width_review_above_m'])
D['flag_review_mt_geometry']=D.flag_review_mt_length|D.flag_review_mt_width|mask(D.flag_mt_width_gt_length)
D['flag_review_ais_geometry']=mask(D.flag_ais_width_gt_length)
base=mask(D.flag_experiment_observation_usable)
for task in REG:
    ok=base&mask(D[f'flag_task_{task}_candidate'])
    if task!='sar_manual_length': ok &= ~D.flag_identity_label_review
    if CONFIG['exclude_review_regression_targets'] and task in ('mt_length','mt_width'): ok &= ~D[f'flag_review_{task}']
    D[f'eligible_{task}']=ok
for family in ['ais','mt']:
    D[f'eligible_{family}_geometry']=base&mask(D[f'flag_task_{family}_geometry_candidate'])&D[f'eligible_{family}_length']&D[f'eligible_{family}_width']
labels=[]; class_tasks={}
for task,(field,flag) in CLASS.items():
    ok=base&mask(D[flag])&D[field].notna()&~D.flag_identity_label_review
    # Preserve original MT labels in metadata, but exclude known non-vessels/ambiguous labels from training proposals.
    if task.startswith('mt_'): ok &= D.taxonomy_status.isin(['specific_label','coarse_or_hazard_label'])
    D[f'eligible_{task}']=ok
    eligible=D.loc[ok]
    allowed=[]
    for label,g in eligible.groupby(field,observed=True):
        n=len(g); v=g.vessel_candidate_group_id.nunique(); a=g.split_group_acquisition_id.nunique()
        screened=n>=CONFIG['min_class_observations'] and v>=CONFIG['min_class_vessel_groups'] and a>=CONFIG['min_class_acquisitions']
        selected=str(label) in CLASS_ALLOWLIST[task] if task in CLASS_ALLOWLIST else screened
        if selected: allowed.append(str(label))
        labels.append(dict(task=task,label=str(label),observations=n,canonical_groups=g.canonical_observation_id.nunique(),vessel_groups=v,acquisitions=a,flag_support_screen=screened,flag_selected=selected))
    D[f'eligible_{task}_supported']=ok&D[field].astype('string').isin(allowed)
    class_tasks[task]=field; class_tasks[task+'_supported']=field
    if task in CLASS_ALLOWLIST: assert set(CLASS_ALLOWLIST[task])<=set(eligible[field].astype(str)),f'Unknown/ineligible class in {task} allowlist'
df_experiment_class_vocabulary=pd.DataFrame(labels,columns=['task','label','observations','canonical_groups','vessel_groups','acquisitions','flag_support_screen','flag_selected'])
df_experiment_class_vocabulary['label_id']=df_experiment_class_vocabulary.groupby('task').label.rank(method='dense').astype(int)-1
selected=df_experiment_class_vocabulary.flag_selected.astype(bool)
df_experiment_class_vocabulary['selected_label_id']=(df_experiment_class_vocabulary.loc[selected].groupby('task').label.rank(method='dense')-1).astype('Int64')
TASKS={**{k:[v] for k,v in REG.items()},'ais_geometry':['ais_length_m','ais_width_m'],'mt_geometry':['mt_length_overall_m','mt_width_extreme_m'],**{k:[v] for k,v in class_tasks.items()}}
ELIG=[f'eligible_{t}' for t in TASKS]
# Explicit outlier review table; no automatic removal of extreme but positive annotations by default.
review_cols=['observation_id','dataset','scene_id','product_type','ais_length_m','ais_width_m','mt_length_overall_m','mt_width_extreme_m','sar_manual_length_m','ais_ship_type_group','mt_elaborated_type','flag_review_mt_length','flag_review_mt_width','flag_review_mt_geometry','flag_review_ais_geometry','flag_identity_conflict']
df_experiment_annotation_review=D.loc[D.flag_review_mt_geometry|D.flag_review_ais_geometry|mask(D.flag_identity_conflict),review_cols].copy()
print('Benchmark step 1 of 4: task eligibility and annotation coverage')
print('Observation-level candidate counts:')
for task,count in D[ELIG].sum().items():
    print(f'{task.removeprefix("eligible_")}: {int(count):,}')
print('Benchmark step 1 of 4 complete')
print('Benchmark step 2 of 4: usable image views, identity components and class coverage constraints')

# Establish usable image views before selecting test observations.
# Keep the whole physical image catalog. image characterization flags are authoritative; avoid suffix collisions.
quality=['image_width_px','image_height_px','image_area_px','image_channel_count','native_dtype','decode_status','layout_status','source_hash_status','flag_single_pixel','flag_tiny_image','flag_all_channels_constant','flag_all_zero','flag_gray_low_information','nonfinite_value_count','band_count_status']
Q=C[['image_id','observation_id',*quality]].copy(); assert Q.set_index('image_id').observation_id.reindex(M.image_id).tolist()==M.observation_id.tolist()
fields=['image_id','observation_id','dataset','source_dataset','scene_id','product_type','image_representation','resolved_polarization','relative_path','filepath','file_sha256','source_image_id','source_image_link_status','content_status']
I=M[fields].merge(Q.drop(columns='observation_id'),on='image_id',validate='one_to_one')
I=I.merge(D[['observation_id','flag_experiment_observation_usable',*GROUPS]],on='observation_id',validate='many_to_one')
I['flag_image_usable']=I.decode_status.eq('ok')&I.source_hash_status.eq('match')&numeric(I.image_area_px).ge(CONFIG['min_image_area'])&~mask(I.flag_single_pixel)&~mask(I.flag_all_zero)&numeric(I.nonfinite_value_count).eq(0)&I.flag_experiment_observation_usable
if CONFIG['exclude_constant_images']: I.flag_image_usable &= ~mask(I.flag_all_channels_constant)
if CONFIG['exclude_gray_low_information']: I.flag_image_usable &= ~mask(I.flag_gray_low_information)
I['flag_image_usable'] &= ~I.band_count_status.eq('review')
I=I.merge(exclusions,on='image_id',validate='one_to_one')
I['flag_image_usable'] &= ~I.flag_research_excluded
I['flag_image_usable'] &= ~I.image_id.isin(omission_images)
I['flag_jpeg_review']=I.image_representation.eq('Standalone_Uint8')&~I.content_status.isin(['exact_native_grayscale','high_native_similarity'])
I['image_view']=I.image_representation+'|'+I.resolved_polarization.astype('string').fillna('native_multiband')
# Native numerical files are single file multiband views, not split into assumed polarization bands.
# Visual dual polarization requires both usable constituent files of the same representation/observation.
pairs=[]
dual_groups=I.loc[I.image_representation.isin(['Patch_RGB','Patch_Uint8','Standalone_Uint8'])].groupby(['observation_id','image_representation'],sort=True)
for (obs,rep),g in progress(dual_groups,total=dual_groups.ngroups,desc='Assembling dual-polarization views'):
    g=g.set_index('resolved_polarization'); assert g.index.is_unique
    for pols in [('VV','VH'),('HH','HV')]:
        if set(pols)<=set(g.index):
            a,b=(g.loc[p] for p in pols)
            pairs.append(dict(view_id=stable_id('dual',[obs,rep,*pols]),observation_id=obs,image_representation=rep,polarization_pair='+'.join(pols),image_id_1=a.image_id,image_id_2=b.image_id,filepath_1=a.filepath,filepath_2=b.filepath,flag_view_usable=bool(a.flag_image_usable and b.flag_image_usable)))
df_experimental_dual_views=pd.DataFrame(pairs,columns=['view_id','observation_id','image_representation','polarization_pair','image_id_1','image_id_2','filepath_1','filepath_2','flag_view_usable'])
df_experimental_images=I.copy()


# Original notebook cell 7
# Union-find is deterministic, with canonical and exact-content edges always protected.
ids=D.observation_id.tolist(); idx={k:i for i,k in enumerate(ids)}
class UnionFind:
    def __init__(self,n): self.p=list(range(n)); self.size=[1]*n
    def find(self,i):
        while i!=self.p[i]: self.p[i]=self.p[self.p[i]]; i=self.p[i]
        return i
    def union(self,i,j):
        a,b=self.find(i),self.find(j)
        if a==b:return
        if self.size[a]<self.size[b]:a,b=b,a
        self.p[b]=a;self.size[a]+=self.size[b]
def components(fields):
    uf=UnionFind(len(D))
    for field in fields:
        for _,g in D.groupby(field,sort=True,observed=True):
            members=g.index.tolist()
            for j in members[1:]:uf.union(members[0],j)
    for a,b in E.loc[E.constraint_type.eq('exact_content'),['observation_id_a','observation_id_b']].itertuples(index=False,name=None): uf.union(idx[a],idx[b])
    groups={}
    for i,k in enumerate(ids):groups.setdefault(uf.find(i),[]).append(k)
    m={}
    for members in groups.values():m.update(dict.fromkeys(members,stable_id('component',members)))
    return D.observation_id.map(m)
# One global split: candidate vessels + canonical observations + informative exact-content edges.
# No acquisition-disjoint constraint: the full strict graph is one connected component.
protocol='static_vessel_disjoint'
ACTIVE=[protocol]
component=components(['canonical_observation_id','vessel_candidate_group_id','split_group_vessel_id'])
D['protocol_component_id']=component
sizes=component.value_counts().sort_index(); group_ids=sizes.index.tolist(); ng=len(sizes)
group_index={g:i for i,g in enumerate(group_ids)}
gi=component.map(group_index).to_numpy(int)
N=CONFIG['test_observations']; assert 0<N<len(D)
# Hard eligibility for test only. All observations (including low-quality records) remain assigned.
usable_gray=set(I.loc[I.flag_image_usable&I.image_representation.eq('Patch_Uint8'),'observation_id'])
usable_any=set(I.loc[I.flag_image_usable,'observation_id'])
D['flag_test_usable_grayscale']=D.observation_id.isin(usable_gray)
D['flag_test_usable_any_image']=D.observation_id.isin(usable_any)
D['flag_test_identity_accepted']=mask(D.flag_has_identity_evidence)&~mask(D.flag_identity_conflict)
D['flag_test_candidate']=D.flag_test_usable_any_image.copy()
if CONFIG['require_test_grayscale']: D['flag_test_candidate'] &= D.flag_test_usable_grayscale
if CONFIG['require_test_identity']: D['flag_test_candidate'] &= D.flag_test_identity_accepted
# Quality scoring: reward available, consistent task targets; unknown optional metadata is not a failure.
# Do NOT score crop size, manual-vs-AIS error, or JPEG/TIFF similarity: these could select easy examples.
length_diff=(numeric(D.ais_length_m)-numeric(D.mt_length_overall_m)).abs()
width_diff=(numeric(D.ais_width_m)-numeric(D.mt_width_extreme_m)).abs()
D['flag_test_length_agreement']=length_diff.le(CONFIG['quality_length_agreement_m'])
D['flag_test_width_agreement']=width_diff.le(CONFIG['quality_width_agreement_m'])
D['flag_test_known_interference']=numeric(D['noise_interference']).gt(0) if 'noise_interference' in D else False
D['flag_test_high_quality_metadata']=(D.eligible_ais_geometry&D.eligible_mt_geometry&D.eligible_ais_class&D.eligible_mt_original&D.flag_test_length_agreement&D.flag_test_width_agreement&~D.flag_review_mt_geometry&~D.flag_test_known_interference&D.flag_test_identity_accepted)
# Display score is bounded 0–10; retain legacy signed score for identical MILP preferences.
from opensarship.quality import metadata_quality
D = D.join(metadata_quality(D))
# A group can only enter test if ALL members are test candidates.
allowed=D.groupby('protocol_component_id').flag_test_candidate.all().reindex(group_ids).to_numpy(bool)
# Preserve at least one eligible TRAIN observation for every original/proposed class.
# For usable classes require a usable training example; for unusable classes preserve metadata.
# Maximize coverage of proposed subtypes first, then other taxonomies.
coverage=[]; class_constraints=[]
for task, (field,_) in CLASS.items():
    for label,g in D.loc[D[f'eligible_{task}']].groupby(field,sort=True,observed=True):
        usable=g.loc[g.flag_test_usable_any_image]
        q=usable if not usable.empty else g
        counts=np.bincount(gi[q.index],minlength=ng)
        # Reserve a training member of every eligible class, even when it has one group.
        class_constraints.append((counts,int(len(q)-1)))
        candidate_group_count=int(np.count_nonzero(counts))
        # Test coverage uses usable image members only; group selection itself enforces quality floor.
        tc=np.bincount(gi[usable.index],minlength=ng)
        coverage.append(dict(task=task,label=str(label),counts=tc,eligible_observations=len(g),usable_observations=len(usable),independent_components=candidate_group_count,eligible_test_components=int(np.count_nonzero((tc>0)&allowed))))
# Force classes with only a single independent component to remain in training.
for counts,limit in class_constraints:
    if np.count_nonzero(counts)==1: allowed[counts>0]=False
# Keep every eligible original metadata class in train even if it lacks a usable image.
for c in coverage:
    c['eligible_test_components']=int(np.count_nonzero((c['counts']>0)&allowed))
assert sizes.to_numpy()[allowed].sum()>=N, 'Too few eligible test observations under current constraints.'
# MILP variables: x_g (binary test group), y_c (binary represented test class),
# plus nonnegative absolute deviations from dataset/product and subtype proportional targets.
# Objective: primary subtype coverage > other class coverage > metadata quality and soft balance.
strata=[]
for (ds,pt),g in D.groupby(['dataset','product_type'],sort=True,observed=True):
    strata.append((str(ds)+' | '+str(pt),np.bincount(gi[g.index],minlength=ng),N*len(g)/len(D)))
# Mild class-distribution preference, without forcing rare categories to disappear from test.
for c in coverage:
    if c['task']=='mt_subtype': strata.append(('subtype | '+c['label'],c['counts'],N*c['counts'].sum()/len(D)))
from opensarship.selection import build_selection_problem
quality=np.bincount(gi,D.test_metadata_quality_score_legacy.to_numpy(float),minlength=ng)/20.
print(f'Candidate components: {ng:,}')
print(f'Eligible TEST components: {int(allowed.sum()):,}')
print(f'Target TEST observations: {N:,}')
print('Constructing the mixed-integer optimization problem.')
selection_problem=build_selection_problem(sizes.to_numpy(),allowed,class_constraints,coverage,strata,quality,N,CONFIG['seed'])
print('Benchmark step 2 of 4 complete')
print('Benchmark step 3 of 4: solve or reuse the frozen TEST assignment')
# Freeze assignments to disk. Re-running uses the exact same test IDs, not a new optimizer result.
# Any change to checkpoint lineage or split-affecting policy requires a conscious removal of the lock.
lock_path=PHASE10_OUTPUT_ROOT/'static_split_lock.json'
lock_payload=dict(revision='3_static_train_test_score10',parents=parent_hashes,config=CONFIG,class_allowlist=CLASS_ALLOWLIST)
lock_signature=hashlib.sha256(json.dumps(lock_payload,sort_keys=True).encode()).hexdigest()
import_path=PHASE10_OUTPUT_ROOT/'import_split_lock.json'
imported=False
if lock_path.exists() or import_path.exists():
    if lock_path.exists():
        lock=json.loads(lock_path.read_text(encoding='utf-8'))
        assert lock['signature']==lock_signature, 'Static split lock differs from current lineage/config. Preserve it before intentionally rebuilding.'
    else:
        from opensarship.layout import read_split_lock
        lock=read_split_lock(import_path)
        assert lock['revision']==lock_payload['revision'] and {k:v for k,v in lock['config'].items() if k!='solver_time_limit_sec'}=={k:v for k,v in CONFIG.items() if k!='solver_time_limit_sec'} and lock['class_allowlist']==CLASS_ALLOWLIST, 'Imported split policy differs'
        imported=True
    test_ids=set(lock['test_observation_ids']); assert len(test_ids)==N and test_ids<=set(ids)
    locked_groups=set(D.loc[D.observation_id.isin(test_ids),'protocol_component_id'])
    x=np.array([int(g in locked_groups) for g in group_ids],dtype=int)
    assert set(D.loc[np.isin(gi,np.flatnonzero(x)),'observation_id'])==test_ids, 'Locked split breaks component membership'
    solver_status=lock['solver_status']; solver_message=lock['solver_message']; solver_gap=lock.get('solver_gap'); reused=True
else:
    print('Optimizing TEST coverage, annotation quality and TRAIN class reservation.')
    print(f"Solver time limit: {CONFIG['solver_time_limit_sec']:g} seconds (excluding model preparation).")
    from opensarship.solver_progress import solver_budget
    with timed_operation('Mixed-integer TEST optimization'), solver_budget(CONFIG['solver_time_limit_sec'], enabled=_run_config.progress_bars):
        result=milp(**selection_problem,options={'time_limit':CONFIG['solver_time_limit_sec'],'mip_rel_gap':0.0})
    if result.x is None: raise RuntimeError(f'No feasible exact-size split found: {result.message}. Increase solver time or review test policies; no constraints were relaxed.')
    raw=result.x[:ng]; x=np.rint(raw).astype(int)
    assert np.max(np.abs(raw-x))<1e-5, 'Nonintegral solver solution'
    solver_status=int(result.status);solver_message=str(result.message);gap=getattr(result,'mip_gap',None);solver_gap=float(gap) if gap is not None and np.isfinite(gap) else None;reused=False
print('Frozen TEST assignment reused.' if reused else 'Solver returned a candidate assignment.')
print(f'Solver status: {solver_status} (0 = optimal; 1 = limit reached)')
print(f'Optimality gap: {solver_gap:.3%} (0% means optimal)' if solver_gap is not None else 'Optimality gap: unavailable')
print('Checking exact TEST size, group integrity and TRAIN class support.')
# Independently validate feasibility, including reused assignments, before freezing anything.
assert (x<=allowed).all() and (x>=0).all() and (x<=1).all()
assert int(sizes.to_numpy()@x)==N,'Exact test count not achieved'
assert all(int(counts@x)<=limit for counts,limit in class_constraints),'Class would be absent from training'
assignment=np.where(x[gi]==1,'test','train')
test_ids=set(D.loc[assignment=='test','observation_id'])
if not reused or imported:
    new_lock=dict(signature=lock_signature,**lock_payload,test_observation_ids=sorted(test_ids),solver_status=solver_status,solver_message=solver_message,solver_gap=solver_gap,scipy_version=scipy.__version__)
    if imported:
        new_lock['imported_lock_sha256']=sha256_file(import_path)
        new_lock['imported_solver_scipy_version']=lock.get('scipy_version')
        new_lock['imported_solver_time_limit_sec']=lock.get('config',{}).get('solver_time_limit_sec')
    temp=lock_path.with_suffix('.tmp');temp.write_text(json.dumps(new_lock,indent=2),encoding='utf-8');temp.replace(lock_path)
D['split']=assignment
print(f'TRAIN observations: {int((assignment=="train").sum()):,}')
print(f'TEST observations: {int((assignment=="test").sum()):,}')
print('Benchmark step 3 of 4 complete')
print('Benchmark step 4 of 4: task support, few-shot manifests, regression baselines and audit figures')
# All images and all VQA records must inherit this one observation-level assignment.
df_experimental_splits=pd.DataFrame(dict(protocol=protocol,observation_id=D.observation_id,protocol_component_id=component,split=assignment,exclusion_reason=''))
require_key(df_experimental_splits,'observation_id')
df_split_feasibility=pd.DataFrame([dict(protocol=protocol,components=ng,largest_component=int(sizes.max()),status='assigned',retained=len(D),excluded=0,test_target=N,test_actual=int((assignment=='test').sum()),solver_status=solver_status,solver_message=solver_message,solver_gap=solver_gap,lock_reused=reused,lock_sha256=sha256_file(lock_path))])
rows=[]
for c in coverage:
    counts=c['counts']; train=int(counts@(1-x)); test=int(counts@x)
    rows.append({**{k:v for k,v in c.items() if k!='counts'},'train_usable_observations':train,'test_usable_observations':test,'train_usable_components':int(np.count_nonzero(counts*(1-x))),'test_usable_components':int(np.count_nonzero(counts*x)),'status':'both' if train and test else ('no_usable_images' if not c['usable_observations'] else 'train_only_single_component' if c['independent_components']==1 else 'train_only_test_ineligible' if not c['eligible_test_components'] else 'train_only_not_selected')})
df_static_class_coverage=pd.DataFrame(rows)
quality_rows=[]
for part,g in D.groupby('split'):
    quality_rows.append(dict(split=part,observations=len(g),metadata_score_mean=g.test_metadata_quality_score.mean(),high_quality_count=int(g.flag_test_high_quality_metadata.sum()),high_quality_fraction=g.flag_test_high_quality_metadata.mean(),complete_ais_geometry=int(g.eligible_ais_geometry.sum()),complete_mt_geometry=int(g.eligible_mt_geometry.sum()),fine_grained_labels=int(g.eligible_mt_subtype.sum()),known_interference=int(g.flag_test_known_interference.sum()),accepted_identity=int(g.flag_test_identity_accepted.sum()),usable_grayscale=int(g.flag_test_usable_grayscale.sum())))
df_static_split_quality=pd.DataFrame(quality_rows)
# Historical-condition slice counts, not claims to reproduce original authors' hidden test set.
# Dual VV/VH refers to usable calibrated/native grayscale views as appropriate.
dual_gray=set(df_experimental_dual_views.loc[df_experimental_dual_views.flag_view_usable&df_experimental_dual_views.image_representation.eq('Patch_Uint8')&df_experimental_dual_views.polarization_pair.eq('VV+VH'),'observation_id'])
cal=set(I.loc[I.flag_image_usable&I.image_representation.eq('Patch_Cal'),'observation_id'])
old_class=D.dataset.eq('OpenSARShip-1')&D.product_type.eq('GRD')&D.observation_id.isin(dual_gray&cal)&D.eligible_mt_original&(D.proposed_subtype.isin(['Bulk Carrier','Container Ship'])|D.proposed_family.eq('Tanker'))
# The authors do not publish exact IDs or per-class counts. This is an approximate condition filter.
old_reg=D.product_type.eq('GRD')&D.observation_id.isin(dual_gray)&D.eligible_ais_geometry
hist=[]
for name,flt,published in [('OSS1_classification_like',old_class,1212),('OSS2_geometry_like_all_available_GRD',old_reg,555)]:
    for part in SPLITS: hist.append(dict(reference_condition=name,split=part,observations=int((flt&D.split.eq(part)).sum()),historical_test_target=published,flag_exact_replication=False))
df_historical_reference_coverage=pd.DataFrame(hist)
display(df_split_feasibility);display(df_static_split_quality);display(df_static_class_coverage.groupby(['task','status']).size())


# Original notebook cell 9
# Audits include residual overlaps under intentionally relaxed protocols.
constraint_rows=[]; split_rows=[]; class_rows=[]; task_rows=[]
protected={
'static_vessel_disjoint':{'canonical_observation_id','vessel_candidate_group_id','exact_content','protocol_component_id','split_group_vessel_id'},
'canonical_disjoint':{'canonical_observation_id','exact_content'},
'vessel_disjoint':{'canonical_observation_id','vessel_candidate_group_id','exact_content'},
'acquisition_disjoint':{'canonical_observation_id','split_group_acquisition_id','exact_content'},
'strict_full':{'canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','exact_content'},
'strict_reduced':{'canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','exact_content'}}
for name,g in df_experimental_splits.groupby('protocol',sort=True):
    z=D.drop(columns='split').merge(g[['observation_id','split']],on='observation_id',validate='one_to_one'); retained=z.loc[z.split.isin(SPLITS)]
    for field in ['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_id','protocol_component_id','split_group_vessel_id']:
        ns=retained.groupby(field,observed=True).split.nunique(); bad=ns[ns.gt(1)].index
        constraint_rows.append(dict(protocol=name,constraint=field,flag_required=field in protected[name],cross_split_groups=len(bad),affected_observations=int(retained[field].isin(bad).sum())))
    lookup=retained.set_index('observation_id').split
    exact=E.loc[E.constraint_type.eq('exact_content')]
    members=pd.concat([exact[['evidence_id',col]].rename(columns={col:'observation_id'}) for col in ['observation_id_a','observation_id_b']],ignore_index=True).drop_duplicates()
    members['split']=members.observation_id.map(lookup);members=members.dropna(subset=['split'])
    ns=members.groupby('evidence_id').split.nunique();bad=ns[ns.gt(1)].index
    constraint_rows.append(dict(protocol=name,constraint='exact_content',flag_required=True,cross_split_groups=len(bad),affected_observations=members.loc[members.evidence_id.isin(bad),'observation_id'].nunique()))
    for part,k in z.groupby('split',sort=True):
        for population,q in [('All',k),*[(str(a)+' | '+str(b),v) for (a,b),v in k.groupby(['dataset','product_type'],observed=True)]]:
            split_rows.append(dict(protocol=name,split=part,population=population,observations=len(q),canonical_groups=q.canonical_observation_id.nunique(),vessel_groups=q.vessel_candidate_group_id.nunique(),acquisitions=q.split_group_acquisition_id.nunique(),identity_conflict_observations=int(mask(q.flag_identity_conflict).sum()),unknown_identity_observations=int((~mask(q.flag_has_identity_evidence)).sum())))
        for task in TASKS:
            q=k.loc[k[f'eligible_{task}']]
            task_rows.append(dict(protocol=name,split=part,task=task,eligible_observations=len(q),canonical_groups=q.canonical_observation_id.nunique(),vessel_groups=q.vessel_candidate_group_id.nunique(),acquisitions=q.split_group_acquisition_id.nunique()))
    for task,field in class_tasks.items():
        q=z.loc[z[f'eligible_{task}']]
        for label,k in q.groupby(field,observed=True):
            for part in SPLITS:
                v=k.loc[k.split.eq(part)]
                class_rows.append(dict(protocol=name,task=task,label=str(label),split=part,observations=len(v),canonical_groups=v.canonical_observation_id.nunique(),vessel_groups=v.vessel_candidate_group_id.nunique(),acquisitions=v.split_group_acquisition_id.nunique()))
df_split_leakage_audit=pd.DataFrame(constraint_rows)
df_experimental_split_summary=pd.DataFrame(split_rows)
df_experimental_task_support=pd.DataFrame(task_rows)
df_experimental_class_support=pd.DataFrame(class_rows,columns=['protocol','task','label','split','observations','canonical_groups','vessel_groups','acquisitions'])
display(df_split_leakage_audit)

# Original notebook cell 11
I=I.merge(D[['observation_id','split']],on='observation_id',validate='many_to_one')
df_experimental_images=I.copy()
df_experimental_dual_views=df_experimental_dual_views.merge(D[['observation_id','split']],on='observation_id',validate='many_to_one')
# Relational manifest: use image/view + observation + global split; avoid expanding all tasks into duplicate records.
view_rows=[]
views=pd.concat([I[['observation_id','image_representation','source_dataset','product_type','image_view','flag_image_usable']].rename(columns={'flag_image_usable':'flag_view_usable'}),
    df_experimental_dual_views.assign(image_view=lambda q:q.image_representation+'|'+q.polarization_pair).merge(D[['observation_id','dataset','product_type']].rename(columns={'dataset':'source_dataset'}),on='observation_id',validate='many_to_one')[['observation_id','image_representation','source_dataset','product_type','image_view','flag_view_usable']]],ignore_index=True)
views=views.loc[views.flag_view_usable].drop_duplicates(['observation_id','image_view'])
for name in ACTIVE:
    z=views.merge(df_experimental_splits.loc[df_experimental_splits.protocol.eq(name),['observation_id','split']],on='observation_id',validate='many_to_one').merge(D[['observation_id',*ELIG,'canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id']],on='observation_id',validate='many_to_one')
    for (part,view),g in z.groupby(['split','image_view'],observed=True):
        for pop,q in [('All',g),*[(str(a)+' | '+str(b),v) for (a,b),v in g.groupby(['source_dataset','product_type'],observed=True)]]:
            for task in TASKS:
                v=q.loc[q[f'eligible_{task}']]
                view_rows.append(dict(protocol=name,split=part,image_view=view,population=pop,task=task,observations=len(v),canonical_groups=v.canonical_observation_id.nunique(),vessel_groups=v.vessel_candidate_group_id.nunique(),acquisitions=v.split_group_acquisition_id.nunique()))
df_experimental_view_support=pd.DataFrame(view_rows)
print('Usable image files:',int(I.flag_image_usable.sum()),'of',len(I));print('Usable dual views:',int(df_experimental_dual_views.flag_view_usable.sum()))

# Original notebook cell 13
# Each episode uses only the selected protocol's training set, with one image per observation,
# and distinct candidate vessels globally across selected classes. No test-set sampling or tuning.
shot_task=CONFIG['few_shot_task'];assert shot_task in class_tasks
shot_field=class_tasks[shot_task]
shot_view=I.loc[I.flag_image_usable&I.image_representation.eq(CONFIG['few_shot_representation'])&I.resolved_polarization.eq(CONFIG['few_shot_polarization']),['observation_id','image_id','filepath']]
require_key(shot_view,'observation_id')
pool=D.loc[D[f'eligible_{shot_task}'],['observation_id',shot_field,'vessel_candidate_group_id','canonical_observation_id']].merge(shot_view,on='observation_id',validate='one_to_one')
shot_labels=sorted(D.loc[D[f'eligible_{shot_task}'],shot_field].astype(str).unique())
shot_rows=[]; shot_support=[]; max_k=max(CONFIG['few_shot_k'])
for name in ACTIVE:
    train=set(df_experimental_splits.loc[df_experimental_splits.protocol.eq(name)&df_experimental_splits.split.eq('train'),'observation_id'])
    p=pool.loc[pool.observation_id.isin(train)].sort_values('observation_id')
    for seed in CONFIG['few_shot_seeds']:
        rng=np.random.default_rng(seed)
        # Randomize within each class, then round-robin scarce classes first. Nested prefixes across K.
        by={str(label):g.iloc[rng.permutation(len(g))].to_dict('records') for label,g in p.groupby(shot_field,observed=True)}
        for label in shot_labels:by.setdefault(label,[])
        order=sorted(by,key=lambda l:(len({r['vessel_candidate_group_id'] for r in by[l]}),l))
        used_v=set();used_c=set(); selected={l:[] for l in order};pos={l:0 for l in order}
        for rank in range(1,max_k+1):
            for label in order:
                while pos[label]<len(by[label]):
                    r=by[label][pos[label]];pos[label]+=1
                    if r['vessel_candidate_group_id'] in used_v or r['canonical_observation_id'] in used_c:continue
                    used_v.add(r['vessel_candidate_group_id']);used_c.add(r['canonical_observation_id']);selected[label].append(r);break
        # Store each selected sample once; rank <= K constructs nested shot populations.
        for label,chosen in selected.items():
            for rank,r in enumerate(chosen,1):shot_rows.append(dict(protocol=name,seed=seed,task=shot_task,label=label,shot_rank=rank,**{k:r[k] for k in ['observation_id','image_id','filepath','vessel_candidate_group_id','canonical_observation_id']}))
            for k in sorted(set(CONFIG['few_shot_k'])):shot_support.append(dict(protocol=name,seed=seed,task=shot_task,label=label,requested_k=k,available_selected=min(k,len(chosen)),flag_complete=len(chosen)>=k))
df_few_shot_samples=pd.DataFrame(shot_rows,columns=['protocol','seed','task','label','shot_rank','observation_id','image_id','filepath','vessel_candidate_group_id','canonical_observation_id'])
df_few_shot_support=pd.DataFrame(shot_support,columns=['protocol','seed','task','label','requested_k','available_selected','flag_complete'])
print('Nested few-shot records:',len(df_few_shot_samples));display(df_few_shot_support.groupby(['protocol','requested_k']).flag_complete.agg(['sum','count']))

# Original notebook cell 15
# Identical complete-case observation populations across all three baselines per protocol/target.
# Fit only train rows; no hyperparameter selection using held-out labels.
# Default model input view: original numerical Patch geometry (dimensions only, never head/tail or filename).
features_native=['patch_width_px','patch_height_px','patch_area_px']
features_sensor=features_native+['range_pixel_spacing_m','azimuth_pixel_spacing_m','sar_incidence_angle_deg','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m']
Freg=D[['observation_id',*features_sensor]].copy()
for f in features_sensor:Freg[f]=numeric(Freg[f])
Freg['is_slc']=D.product_type.eq('SLC').astype(float)
# Log-transform positive geometry/spacing for a simple fixed nonlinear feature basis; no target transform.
for f in features_sensor:
    if f!='sar_incidence_angle_deg': Freg[f]=np.log1p(Freg[f].where(Freg[f]>0))
features_sensor=features_sensor+['is_slc']
usable_patch=set(I.loc[I.flag_image_usable&I.image_representation.eq('Patch'),'observation_id'])
pred_rows=[]; model_rows=[]; baseline_coverage=[]
def fit_ridge(train,test,cols,target):
    x=train[cols].to_numpy(float); y=train[target].to_numpy(float);mu=x.mean(0);sd=x.std(0);sd[sd==0]=1
    x=(x-mu)/sd; design=np.column_stack([np.ones(len(x)),x]); penalty=np.diag([0.]+[CONFIG['ridge_alpha']]*len(cols))
    coef=np.linalg.solve(design.T@design+penalty,design.T@y)
    predicted=np.column_stack([np.ones(len(test)),(test[cols].to_numpy(float)-mu)/sd])@coef
    return np.maximum(predicted,0.),dict(features=cols,mean=mu.tolist(),scale=sd.tolist(),coefficients=coef.tolist(),ridge_alpha=CONFIG['ridge_alpha'],prediction_floor_m=0.,input_transform='log1p positive geometry/spacing; incidence and is_slc unchanged; standardize on train')
for name in ACTIVE:
    split=df_experimental_splits.loc[df_experimental_splits.protocol.eq(name),['observation_id','split']]
    for task,target in REG.items():
        pop=D.loc[D[f'eligible_{task}']&D.observation_id.isin(usable_patch),['observation_id','dataset','product_type','flag_has_metadata_supported_jpeg',target,'canonical_observation_id','vessel_candidate_group_id']].merge(Freg,on='observation_id',validate='one_to_one').merge(split,on='observation_id',validate='one_to_one')
        pop[target]=numeric(pop[target]); complete=pop.dropna(subset=features_sensor+[target]);train=complete.loc[complete.split.eq('train')];test=complete.loc[complete.split.eq('test')]
        for part in SPLITS:
            baseline_coverage.append(dict(protocol=name,target=target,split=part,eligible_patch_rows=int(pop.split.eq(part).sum()),complete_case_rows=int(complete.split.eq(part).sum())))
        if len(train)<2 or test.empty:continue
        med=float(train[target].median()); predictions={'constant_median':np.full(len(test),med)}
        specs={'constant_median':dict(training_median_m=med)}
        for label,cols in [('native_geometry',features_native),('sensor_aware_geometry',features_sensor)]:predictions[label],specs[label]=fit_ridge(train,test,cols,target)
        for label,yhat in predictions.items():
            model_rows.append(dict(protocol=name,target=target,baseline=label,training_rows=len(train),specification_json=json.dumps(specs[label])))
            out=test[['observation_id','dataset','product_type','split','flag_has_metadata_supported_jpeg','canonical_observation_id','vessel_candidate_group_id']].copy();out['protocol']=name;out['target']=target;out['baseline']=label;out['actual_m']=test[target].to_numpy(float);out['predicted_m']=yhat;pred_rows.append(out)
df_regression_baseline_predictions=pd.concat(pred_rows,ignore_index=True) if pred_rows else pd.DataFrame(columns=['observation_id','dataset','product_type','split','flag_has_metadata_supported_jpeg','canonical_observation_id','vessel_candidate_group_id','protocol','target','baseline','actual_m','predicted_m'])
df_regression_baseline_models=pd.DataFrame(model_rows,columns=['protocol','target','baseline','training_rows','specification_json'])
df_regression_baseline_coverage=pd.DataFrame(baseline_coverage)
rows=[]
for (name,target,model,part),g in df_regression_baseline_predictions.groupby(['protocol','target','baseline','split'],observed=True):
    strata=[('All',g),*[(str(a)+' | '+str(b),v) for (a,b),v in g.groupby(['dataset','product_type'],observed=True)],*[(str(a),v) for a,v in g.groupby('product_type',observed=True)],('JPEG subset',g.loc[mask(g.flag_has_metadata_supported_jpeg)])]
    for pop,q in strata:
        if q.empty:continue
        error=q.predicted_m-q.actual_m;den=((q.actual_m-q.actual_m.mean())**2).sum()
        rows.append(dict(protocol=name,target=target,baseline=model,split=part,population=pop,n=len(q),mae_m=error.abs().mean(),rmse_m=np.sqrt((error**2).mean()),mean_bias_m=error.mean(),median_absolute_error_m=error.abs().median(),r2=1-(error**2).sum()/den if den>0 else np.nan))
df_regression_baseline_metrics=pd.DataFrame(rows,columns=['protocol','target','baseline','split','population','n','mae_m','rmse_m','mean_bias_m','median_absolute_error_m','r2'])
display(df_regression_baseline_metrics.query("split=='test' and population=='All'"))

# Original notebook cell 17
plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'savefig.bbox':'tight'})
figure_rows=[]
def savefig(fig,name):
    for ext in ['png','pdf']:
        path=PHASE10_OUTPUT_ROOT/'figures'/f'{name}.{ext}';fig.savefig(path,dpi=CONFIG['figure_dpi'],facecolor='white');figure_rows.append(dict(figure=name,relative_filepath=path.relative_to(PHASE10_OUTPUT_ROOT).as_posix(),sha256=sha256_file(path)))
    plt.close(fig)
s=df_experimental_split_summary.query("population=='All'").pivot(index='protocol',columns='split',values='observations').reindex(columns=SPLITS,fill_value=0).fillna(0)
fig,ax=plt.subplots(figsize=(10,4));s.plot.barh(stacked=True,ax=ax);ax.set_xlabel('Product-specific observations');ax.set_ylabel('');ax.set_title('Experimental partition populations');savefig(fig,'01_split_populations')
q=df_regression_baseline_metrics.query("split=='test' and population=='All'")
if not q.empty:
    fig,axes=plt.subplots(2,3,figsize=(15,8));axes=axes.ravel()
    for ax,(task,target) in zip(axes,REG.items()):
        z=q.loc[q.target.eq(target)].pivot(index='protocol',columns='baseline',values='mae_m')
        if not z.empty:z.reindex(columns=['constant_median','native_geometry','sensor_aware_geometry']).plot.bar(ax=ax,legend=False,rot=30)
        ax.set_title(task.replace('_',' '));ax.set_ylabel('MAE (m)');ax.set_xlabel('')
    axes[-1].axis('off'); handles,leg=next(((a.get_legend_handles_labels()) for a in axes if a.get_legend_handles_labels()[0]),([],[]));fig.legend(handles,leg,loc='upper center',ncol=3);fig.tight_layout(rect=[0,0,1,.94]);savefig(fig,'02_geometric_baselines')
if not df_few_shot_support.empty:
    q=df_few_shot_support.groupby(['protocol','requested_k']).flag_complete.mean().unstack(0)
    fig,ax=plt.subplots(figsize=(8,4));q.plot(marker='o',ax=ax);ax.set_ylabel('Fraction of selected classes meeting K');ax.set_xlabel('Shots per class');ax.set_ylim(0,1.05);ax.set_title('Few-shot availability across random seeds');savefig(fig,'03_few_shot_support')
fig,axes=plt.subplots(1,2,figsize=(11,4))
q=df_static_split_quality.set_index('split').reindex(SPLITS)
q.high_quality_fraction.mul(100).plot.bar(ax=axes[0],rot=0);axes[0].set_ylabel('High-quality metadata (%)');axes[0].set_title('Metadata quality by split')
p=df_static_class_coverage.query("task=='mt_subtype'").status.value_counts();p.plot.barh(ax=axes[1]);axes[1].set_xlabel('Subtype categories');axes[1].set_title('Fine-grained class coverage')
fig.tight_layout();savefig(fig,'04_metadata_quality_and_class_coverage')
df_phase10_figure_manifest=pd.DataFrame(figure_rows,columns=['figure','relative_filepath','sha256'])
df_experiment_task_manifest=pd.DataFrame([dict(task=t,target_fields_json=json.dumps(cols),eligibility_field=f'eligible_{t}',target_kind='classification' if t in class_tasks else 'regression',model_input_policy='image pixels; sensor metadata only in explicitly controlled experiment',split_join_key='observation_id',target_units='class label' if t in class_tasks else 'm') for t,cols in TASKS.items()])
# Demonstration of a reproducible model-ready manifest, with only one representation and polarization.
# Use these joins for future VQA generation: all questions/answers from one observation inherit one split.
def select_experiment(protocol='static_vessel_disjoint',split='train',task='mt_subtype_supported',representation='Patch_Uint8',polarization='VV'):
    assert protocol in ACTIVE and split in SPLITS and task in TASKS
    ss=df_experimental_splits.loc[df_experimental_splits.protocol.eq(protocol)&df_experimental_splits.split.eq(split),['observation_id','split']]
    images=I.loc[I.flag_image_usable&I.image_representation.eq(representation)].copy()
    images=images.loc[images.resolved_polarization.eq(polarization)] if polarization is not None else images.loc[images.resolved_polarization.isna()]
    labels=D.loc[D[f'eligible_{task}'],['observation_id',*TASKS[task]]]
    return images[['image_id','observation_id','filepath','relative_path','dataset','source_dataset','product_type','resolved_polarization']].merge(ss,on='observation_id',validate='many_to_one').merge(labels,on='observation_id',validate='many_to_one')
display(select_experiment(protocol=ACTIVE[0]).head())

# Original notebook cell 19
df_experimental_observations=D.copy()
checks=[]
def check(name,observed,expected):checks.append(dict(check=name,observed=int(observed),expected=int(expected),flag_matches_target=bool(observed==expected)))
check('observations_preserved',len(D),len(O));check('unique_observations',D.observation_id.nunique(),len(O));check('images_preserved',len(I),len(M));check('unique_images',I.image_id.nunique(),len(M))
original=O.set_index('observation_id').sort_index();after=D.set_index('observation_id').sort_index()[original.columns]
try:pd.testing.assert_frame_equal(original,after,check_exact=True,check_dtype=True);preserved=True
except AssertionError:preserved=False
check('original_compiled_preserved',preserved,True)
check('split_row_conservation',len(df_experimental_splits),len(D)*df_experimental_splits.protocol.nunique())
check('split_unique_keys',df_experimental_splits.duplicated(['protocol','observation_id']).sum(),0)
check('required_constraint_violations',df_split_leakage_audit.loc[df_split_leakage_audit.flag_required,'cross_split_groups'].sum(),0)
check('active_protocols_nonempty_partitions',sum(set(df_experimental_splits.loc[df_experimental_splits.protocol.eq(p),'split'])>=set(SPLITS) for p in ACTIVE),len(ACTIVE))
check('unknown_split_values',(~df_experimental_splits.split.isin(SPLITS)).sum(),0)
check('image_observation_coverage',I.observation_id.isin(D.observation_id).sum(),len(I))
check('explicit_research_exclusions_in_usable_images',(I.flag_image_usable&I.flag_research_excluded).sum(),0)
check('omitted_images_in_usable_images',(I.flag_image_usable&I.image_id.isin(omission_images)).sum(),0)
check('omitted_observations_in_test',(D.split.eq('test')&D.flag_observation_omitted).sum(),0)
check('degenerate_observations_in_usable_images',(I.flag_image_usable&~I.flag_experiment_observation_usable).sum(),0)
# Each image source reference inherits the same observation and all global split assignments.
lookup=I.set_index('image_id').observation_id
check('source_image_observation_disagreements',I.source_image_id.map(lookup).ne(I.observation_id).sum(),0)
for j in [1,2]:check(f'dual_view_member_{j}_observation_disagreements',df_experimental_dual_views[f'image_id_{j}'].map(lookup).ne(df_experimental_dual_views.observation_id).sum(),0)
check('unique_dual_views',df_experimental_dual_views.view_id.nunique(),len(df_experimental_dual_views))
shot=df_few_shot_samples.merge(df_experimental_splits[['protocol','observation_id','split']],on=['protocol','observation_id'],validate='many_to_one')
check('few_shot_not_train',shot.split.ne('train').sum(),0)
check('few_shot_repeated_vessels',shot.duplicated(['protocol','seed','vessel_candidate_group_id']).sum(),0)
check('few_shot_repeated_canonical_groups',shot.duplicated(['protocol','seed','canonical_observation_id']).sum(),0)
check('few_shot_nonconsecutive_ranks',sum(list(g.shot_rank.sort_values())!=list(range(1,len(g)+1)) for _,g in shot.groupby(['protocol','seed','label'])),0)
check('few_shot_unusable_images',(~shot.image_id.isin(I.loc[I.flag_image_usable,'image_id'])).sum(),0)
P=df_regression_baseline_predictions
check('baseline_prediction_unique_keys',P.duplicated(['protocol','target','baseline','observation_id']).sum(),0)
check('baseline_prediction_not_heldout',P.split.ne('test').sum(),0)
check('baseline_split_disagreements',P.merge(df_experimental_splits[['protocol','observation_id','split']],on=['protocol','observation_id'],validate='many_to_one',suffixes=('_prediction','_assigned')).eval('split_prediction != split_assigned').sum(),0)
check('baseline_incomplete_method_sets',P.groupby(['protocol','target','observation_id']).baseline.nunique().ne(3).sum(),0)
check('baseline_nonfinite_predictions',(~np.isfinite(numeric(P.predicted_m))).sum(),0)
check('exact_test_observation_count',D.split.eq('test').sum(),CONFIG['test_observations'])
check('train_observation_count',D.split.eq('train').sum(),len(D)-CONFIG['test_observations'])
check('test_ineligible_observations',(D.split.eq('test')&~D.flag_test_candidate).sum(),0)
check('component_partition_overlap',D.groupby('protocol_component_id').split.nunique().gt(1).sum(),0)
check('class_training_reservation_violations',sum(int(counts@x)>limit for counts,limit in class_constraints),0)
check('single_component_classes_in_test',sum(int(counts@x)>0 for counts,limit in class_constraints if np.count_nonzero(counts)==1),0)
check('image_split_disagreement',I.split.ne(I.observation_id.map(D.set_index('observation_id').split)).sum(),0)
check('dual_view_split_disagreement',df_experimental_dual_views.split.ne(df_experimental_dual_views.observation_id.map(D.set_index('observation_id').split)).sum(),0)
# Audit the published lock, not a branch-local variable (fresh, reused or imported).
from opensarship.layout import read_split_lock
check('lock_exact_test_ids',len(set(read_split_lock(lock_path)['test_observation_ids']).symmetric_difference(set(D.loc[D.split.eq('test'),'observation_id']))),0)
df_phase10_readiness=pd.DataFrame(checks)
review=[('original_observations',len(D)),('physical_files',len(I)),('usable_image_files',int(I.flag_image_usable.sum())),('single_pixel_observations_excluded',int(numeric(D.patch_area_px).eq(1).sum())),('policy_omitted_observations',int(D.flag_observation_omitted.sum())),('mt_length_review_observations',int(D.flag_review_mt_length.sum())),('mt_width_review_observations',int(D.flag_review_mt_width.sum())),('train_observations',int(D.split.eq('train').sum())),('test_observations',int(D.split.eq('test').sum())),('fine_subtypes_in_both',int(df_static_class_coverage.query("task=='mt_subtype' and status=='both'").shape[0])),('fine_subtypes_train_only',int(df_static_class_coverage.query("task=='mt_subtype' and status!='both'").shape[0])),('few_shot_incomplete_class_k_cases',int((~df_few_shot_support.flag_complete.astype(bool)).sum())),('few_shot_samples',len(shot)),('baseline_predictions',len(P)),('figure_files',len(figure_rows))]
df_phase10_review_metrics=pd.DataFrame(review,columns=['metric','value'])
display(df_phase10_readiness);display(df_phase10_review_metrics)
print(f'Structural checks passed: {int(df_phase10_readiness.flag_matches_target.sum())}/{len(df_phase10_readiness)}')

# Original notebook cell 21
PRIMARY=['df_experimental_observations','df_experimental_images','df_experimental_dual_views','df_experimental_splits','df_experiment_class_vocabulary','df_few_shot_samples','df_regression_baseline_predictions','df_regression_baseline_models','df_experiment_task_manifest']
REPORTS=['df_split_feasibility','df_split_leakage_audit','df_experimental_split_summary','df_experimental_task_support','df_experimental_class_support','df_experimental_view_support','df_experiment_annotation_review','df_few_shot_support','df_regression_baseline_coverage','df_regression_baseline_metrics','df_phase10_figure_manifest','df_phase10_readiness','df_phase10_review_metrics','df_static_class_coverage','df_static_split_quality','df_historical_reference_coverage']
PHASE10_TABLES={n:globals()[n] for n in PRIMARY+REPORTS}
exports=[]
if _run_config.export_csv:
    for name,frame in PHASE10_TABLES.items():
        path=PHASE10_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports')/f'{name}.csv'; frame.to_csv(path,index=False,encoding='utf-8-sig')
        back=pd.read_csv(path,encoding='utf-8-sig',low_memory=False);assert back.shape==frame.shape and list(back.columns)==list(frame.columns),name
        exports.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE10_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),sha256=sha256_file(path)))
checkpoint=dict(phase=10,checkpoint_version='1.0',implementation_revision='3_static_train_test_score10',static_split_lock_sha256=sha256_file(lock_path),created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,experiment_config=CONFIG,class_allowlist=CLASS_ALLOWLIST,**parent_hashes,structural_ready=bool(df_phase10_readiness.flag_matches_target.all()),taxonomy_finalized=False,split_assigned=True,active_protocols=ACTIVE,dataframes=PHASE10_TABLES)
path=PHASE10_OUTPUT_ROOT/'opensarship_benchmark.json.gz';write_checkpoint(checkpoint,path,compression='gzip')
back=read_checkpoint(path,compression='gzip')
for name,frame in PHASE10_TABLES.items():pd.testing.assert_frame_equal(frame,back['dataframes'][name],check_exact=True,check_dtype=True)
del back
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'};manifest.update(checkpoint=path.name,checkpoint_sha256=sha256_file(path),exports=exports,csv_files_validated=len(exports),checkpoint_exact_matches=len(PHASE10_TABLES),figure_files=len(figure_rows))
(PHASE10_OUTPUT_ROOT/'export_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
print('Validated CSV exports:',len(exports),'| Exact checkpoint matches:',len(PHASE10_TABLES))
assert checkpoint['structural_ready'],'Review failed checks before using these experimental partitions.'
print('Benchmark step 4 of 4 complete')
