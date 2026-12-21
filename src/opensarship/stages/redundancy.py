"""Migrated research stage: redundancy.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_06_Cross_Dataset_Redundancy_Analysis(1).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 3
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
import math, re, struct
from collections import defaultdict
from PIL import Image
PHASE5_CHECKPOINT_FILE = OUTPUT_ROOT / 'association' / 'opensarship_association.json.gz'
phase5 = read_checkpoint(PHASE5_CHECKPOINT_FILE, compression='gzip')
assert phase5['phase']==5 and phase5['checkpoint_version']=='1.0'
assert phase5['structural_ready'] and phase5['dataframes']['df_phase5_readiness']['flag_matches_target'].all()
assert all(phase5[k]==v for k,v in parent_hashes.items()), 'Checkpoint lineage mismatch'
parent_hashes['phase5_sha256']=sha256_file(PHASE5_CHECKPOINT_FILE)
for name,frame in phase5['dataframes'].items(): globals()[name]=frame
PHASE6_OUTPUT_ROOT=OUTPUT_ROOT/'redundancy'
PHASE6_OUTPUT_ROOT.mkdir(parents=True,exist_ok=True)
O=df_observation_metadata.copy(); I=df_image_metadata.copy(); J=df_uint8_metadata.copy()
for frame,key in [(O,'observation_id'),(I,'filepath'),(J,'filepath')]:
    assert frame[key].notna().all() and frame[key].is_unique
assert set(I.observation_id)==set(O.observation_id)
assert J.flag_jpeg_metadata_supported.all() and J.linked_observation_id.notna().all()
assert set(J.linked_observation_id)<=set(O.observation_id)
assert set(J.candidate_source_filepath)<=set(I.filepath)
assert O.data_take_group_id.notna().all()
CONFIG = dict(min_informative_pixels=16, min_gray_std=2.0,
              native_mae_max=0.04, native_pearson_min=0.95,
              spatial_review_radius_m=250.0, identity_match_radius_m=500.0,
              max_sar_time_difference_sec=60.0, max_decode_pixels=10_000_000,
              progress_every=5000)
print('Checkpoint lineage verified.')
print(f'Observations: {len(O):,}')
print(f'Source images: {len(I):,}')
print(f'Standalone JPEGs: {len(J):,}')
print(CONFIG)

# Original notebook cell 5
def gray_image(path):
    with Image.open(path) as img:
        w,h=img.size; mode=img.mode
        if getattr(img,'n_frames',1)!=1: raise ValueError('multi-frame visual image requires review')
        if w*h>CONFIG['max_decode_pixels']: raise ValueError('decode pixel limit exceeded')
        if mode not in ('L','RGB','RGBA','P','1','LA','CMYK','YCbCr'):
            raise ValueError(f'unsupported grayscale conversion from {mode}')
        a=np.asarray(img.convert('L'),dtype=np.uint8).copy()
    return a,mode

def gray_digest(a):
    return hashlib.sha256(struct.pack('>QQ',*a.shape)+a.tobytes()).hexdigest()

def informative(a):
    return a.size>=CONFIG['min_informative_pixels'] and float(a.std())>=CONFIG['min_gray_std']

src=I[['dataset','relative_path','filepath','size_bytes','observation_id','image_representation']].copy()
jpg=J[['dataset','relative_path','filepath','size_bytes','linked_observation_id']].rename(columns={'linked_observation_id':'observation_id'})
jpg['image_representation']='Standalone_Uint8'
files=pd.concat([src,jpg],ignore_index=True)
assert files.filepath.is_unique and not files.duplicated(['dataset','relative_path']).any()
from opensarship.runtime import ordered_map

def audit_file(r):
    d=r._asdict(); d.update(file_sha256=None,actual_size_bytes=None,file_status='unreadable',file_error=None,
                           gray_sha256=None,gray_status='not_requested',gray_error=None,gray_mode=None,
                           gray_width_px=None,gray_height_px=None,gray_std=None,gray_informative=None)
    try:
        path=Path(r.filepath); before=path.stat(); d['actual_size_bytes']=before.st_size
        d['file_sha256']=sha256_file(path)
        after=path.stat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
            d['file_status']='changed_during_read'; d['file_sha256']=None
        else: d['file_status']='ok' if before.st_size==r.size_bytes else 'size_changed'
    except Exception as exc: d['file_error']=str(exc)
    if r.image_representation in ('Patch_Uint8','Standalone_Uint8'):
        try:
            a,mode=gray_image(r.filepath)
            d.update(gray_sha256=gray_digest(a),gray_status='ok',gray_mode=mode,
                     gray_width_px=a.shape[1],gray_height_px=a.shape[0],gray_std=float(a.std()),gray_informative=informative(a))
        except Exception as exc: d.update(gray_status='unreadable',gray_error=str(exc))
    return d


file_records = list(progress(ordered_map(audit_file, files.itertuples(index=False)),
                             total=len(files), desc="Hashing and auditing source files"))
df_file_hash_audit=pd.DataFrame(file_records)
assert len(df_file_hash_audit)==len(I)+len(J)
df_file_audit_summary=df_file_hash_audit.groupby(['dataset','image_representation','file_status','gray_status'],dropna=False).size().rename('file_count').reset_index()
display(df_file_audit_summary)

# Original notebook cell 7
def compare_gray(source,target):
    native=source.shape==target.shape
    if native: aligned=source
    else:
        resampling=getattr(Image,'Resampling',Image)
        aligned=np.asarray(Image.fromarray(source).resize((target.shape[1],target.shape[0]),resampling.BILINEAR))
    x=aligned.astype(np.float64).ravel(); y=target.astype(np.float64).ravel()
    delta=x-y; mae=float(np.abs(delta).mean()/255); rmse=float(np.sqrt(np.mean(delta**2))/255)
    corr=float(np.corrcoef(x,y)[0,1]) if x.size>1 and x.std()>0 and y.std()>0 else np.nan
    info=informative(source) and informative(target) and informative(aligned)
    exact=native and np.array_equal(source,target)
    high=info and mae<=CONFIG['native_mae_max'] and np.isfinite(corr) and corr>=CONFIG['native_pearson_min']
    if not info: status='low_information'
    elif exact: status='exact_native_grayscale'
    elif high and native: status='high_native_similarity'
    elif high: status='resize_similarity_candidate'
    elif native: status='native_similarity_review'
    else: status='shape_mismatch_review'
    return dict(source_width_px=source.shape[1],source_height_px=source.shape[0],jpeg_width_px=target.shape[1],jpeg_height_px=target.shape[0],
                flag_native_shape_match=native,flag_native_grayscale_equal=exact,flag_informative_pair=info,
                normalized_mae=mae,normalized_rmse=rmse,pearson_r=corr,comparison_transform='identity' if native else 'bilinear_resize',content_status=status)

# Small deterministic regression checks; these do not imply testing on real SAR pixels.
a=np.arange(64,dtype=np.uint8).reshape(8,8)*4
assert compare_gray(a,a)['content_status']=='exact_native_grayscale'
assert compare_gray(a,255-a)['content_status']=='native_similarity_review'
assert compare_gray(np.zeros((1,1),np.uint8),np.zeros((1,1),np.uint8))['content_status']=='low_information'
lookup=df_file_hash_audit.set_index('filepath')
pair_records=[]
for n,r in enumerate(progress(J.itertuples(index=False), total=len(J), desc="Comparing JPEG and TIFF content"),1):
    d=dict(filepath=r.filepath,candidate_source_filepath=r.candidate_source_filepath,observation_id=r.linked_observation_id,
           source_dataset=r.candidate_source_dataset,polarization=r.linked_polarization,content_status='unassessable',error=None)
    try:
        s=lookup.loc[r.candidate_source_filepath]; j=lookup.loc[r.filepath]
        if s.gray_status!='ok' or j.gray_status!='ok': raise ValueError('one or both images failed grayscale decoding')
        a,_=gray_image(r.candidate_source_filepath); b,_=gray_image(r.filepath)
        if gray_digest(a)!=s.gray_sha256 or gray_digest(b)!=j.gray_sha256: raise ValueError('decoded image changed after file audit')
        d.update(compare_gray(a,b))
    except Exception as exc: d['error']=str(exc)
    pair_records.append(d)
PAIR_METRICS=['source_width_px','source_height_px','jpeg_width_px','jpeg_height_px','flag_native_shape_match','flag_native_grayscale_equal','flag_informative_pair','normalized_mae','normalized_rmse','pearson_r','comparison_transform']
df_jpeg_content_audit=pd.DataFrame(pair_records).reindex(columns=['filepath','candidate_source_filepath','observation_id','source_dataset','polarization','content_status','error',*PAIR_METRICS])
df_jpeg_content_summary=df_jpeg_content_audit.groupby(['source_dataset','polarization','content_status'],dropna=False).size().rename('image_count').reset_index()
display(df_jpeg_content_summary)
print(df_jpeg_content_audit.content_status.value_counts())

# Original notebook cell 9
hash_members=[]; hash_groups=[]
for kind,col,mask in [('bytes','file_sha256',df_file_hash_audit.file_sha256.notna()),
                      ('informative_gray','gray_sha256',df_file_hash_audit.gray_informative.eq(True)),
                      ('low_information_gray','gray_sha256',df_file_hash_audit.gray_informative.eq(False))]:
    for digest,g in df_file_hash_audit.loc[mask & df_file_hash_audit[col].notna()].groupby(col):
        if g.observation_id.nunique()<2: continue
        gid=kind+'|'+digest
        hash_groups.append(dict(hash_group_id=gid,hash_kind=kind,file_count=len(g),observation_count=g.observation_id.nunique(),dataset_count=g.dataset.nunique()))
        hash_members.extend(dict(hash_group_id=gid,hash_kind=kind,observation_id=r.observation_id,filepath=r.filepath,dataset=r.dataset) for r in g.itertuples(index=False))
df_exact_content_groups=pd.DataFrame(hash_groups,columns=['hash_group_id','hash_kind','file_count','observation_count','dataset_count'])
df_exact_content_members=pd.DataFrame(hash_members,columns=['hash_group_id','hash_kind','observation_id','filepath','dataset'])
display(df_exact_content_groups.groupby('hash_kind').agg(groups=('hash_group_id','size'),files=('file_count','sum')))

# Original notebook cell 11
class UnionFind:
    def __init__(self,keys): self.parent={k:k for k in keys}; self.size={k:1 for k in keys}
    def find(self,k):
        while self.parent[k]!=k:
            self.parent[k]=self.parent[self.parent[k]]; k=self.parent[k]
        return k
    def union(self,a,b):
        a=self.find(a); b=self.find(b)
        if a==b: return
        if self.size[a]<self.size[b]: a,b=b,a
        self.parent[b]=a; self.size[a]+=self.size[b]
    def components(self):
        groups=defaultdict(list)
        for k in self.parent: groups[self.find(k)].append(k)
        return [sorted(v) for v in groups.values()]

def stable_id(prefix,members):
    return prefix+'|'+hashlib.sha256(json.dumps(sorted(members),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def accepted_mmsi(v):
    s=str(v)
    return s if re.fullmatch(r'[2-7][0-9]{8}',s) and len(set(s))>1 else None

def accepted_imo(v):
    s=str(v)
    return s if re.fullmatch(r'[0-9]{7}',s) and len(set(s))>1 and sum(int(d)*w for d,w in zip(s[:6],range(7,1,-1)))%10==int(s[-1]) else None

assert accepted_imo('9074729')=='9074729' and accepted_imo('9074720') is None
assert accepted_mmsi('000000000') is None
keys=O.observation_id.tolist(); identity=O[['observation_id','scene_id','dataset','data_take_group_id','ais_mmsi','ais_imo','ais_vessel_name','ais_callsign']].copy()
identity['identity_mmsi']=identity.ais_mmsi.map(accepted_mmsi)
identity['identity_imo']=identity.ais_imo.map(accepted_imo)
identity['flag_has_identity_evidence']=identity[['identity_mmsi','identity_imo']].notna().any(axis=1)
vessel_uf=UnionFind(keys); identity_evidence=[]
for col in ['identity_mmsi','identity_imo']:
    for val,g in identity.dropna(subset=[col]).groupby(col):
        ids=sorted(g.observation_id.tolist())
        for other in ids[1:]:
            vessel_uf.union(ids[0],other)
            identity_evidence.append(dict(observation_id_a=ids[0],observation_id_b=other,evidence_type=col,evidence_value=val))
df_vessel_identity_edges=pd.DataFrame(identity_evidence,columns=['observation_id_a','observation_id_b','evidence_type','evidence_value'])
vmap={}
for members in vessel_uf.components():
    gid=stable_id('vessel_candidate',members)
    vmap.update(dict.fromkeys(members,gid))
identity['vessel_candidate_group_id']=identity.observation_id.map(vmap)
df_vessel_groups=identity.groupby('vessel_candidate_group_id').agg(observation_count=('observation_id','size'),scene_count=('scene_id','nunique'),data_take_count=('data_take_group_id','nunique'),dataset_count=('dataset','nunique'),accepted_mmsi_count=('identity_mmsi','nunique'),accepted_imo_count=('identity_imo','nunique'),name_count=('ais_vessel_name','nunique')).reset_index()
df_vessel_groups['flag_identity_conflict']=df_vessel_groups.accepted_mmsi_count.gt(1)|df_vessel_groups.accepted_imo_count.gt(1)
df_vessel_identity=identity.merge(df_vessel_groups[['vessel_candidate_group_id','flag_identity_conflict']],on='vessel_candidate_group_id',validate='many_to_one')
print('Observations with accepted identity evidence:',identity.flag_has_identity_evidence.sum())
print('Repeated candidate identity groups:',df_vessel_groups.observation_count.gt(1).sum())
print('Conflicting candidate identity groups:',df_vessel_groups.flag_identity_conflict.sum())

# Original notebook cell 13
def pair_candidates(a,b,pair):
    records=[]
    b=b.reset_index(drop=True)
    lonb=np.deg2rad(b.sar_longitude.to_numpy(dtype=float,na_value=np.nan)); latb=np.deg2rad(b.sar_latitude.to_numpy(dtype=float,na_value=np.nan))
    bm=b.identity_mmsi.fillna('').to_numpy(dtype=str); bi=b.identity_imo.fillna('').to_numpy(dtype=str)
    for aa in range(0,len(a),128):
        chunk=a.iloc[aa:aa+128]
        lona=np.deg2rad(chunk.sar_longitude.to_numpy(dtype=float,na_value=np.nan))[:,None]; lata=np.deg2rad(chunk.sar_latitude.to_numpy(dtype=float,na_value=np.nan))[:,None]
        h=np.sin((latb-lata)/2)**2+np.cos(lata)*np.cos(latb)*np.sin((lonb-lona)/2)**2
        dist=6371008.8*2*np.arcsin(np.sqrt(np.clip(h,0,1)))
        am=chunk.identity_mmsi.fillna('').to_numpy(dtype=str)[:,None]; ai=chunk.identity_imo.fillna('').to_numpy(dtype=str)[:,None]
        sm=(am!='')&(am==bm); si=(ai!='')&(ai==bi)
        conflict=((am!='')&(bm!='')&(am!=bm))|((ai!='')&(bi!='')&(ai!=bi))
        for i,j in zip(*np.where(sm|si|(dist<=CONFIG['spatial_review_radius_m']))):
            ra=chunk.iloc[i]; rb=b.iloc[j]; d=float(dist[i,j])
            dt=abs((ra.sar_datetime_utc-rb.sar_datetime_utc).total_seconds()) if pd.notna(ra.sar_datetime_utc) and pd.notna(rb.sar_datetime_utc) else np.nan
            strong=bool(pair.flag_grd_slc_pair and pair.overlap_sec>0 and pair.flag_same_polarization_configuration and pair.flag_same_acquisition_mode and (sm[i,j] or si[i,j]) and not conflict[i,j] and d<=CONFIG['identity_match_radius_m'] and dt<=CONFIG['max_sar_time_difference_sec'])
            records.append(dict(scene_pair_id=pair.scene_pair_id,scene_id_a=pair.scene_id_a,scene_id_b=pair.scene_id_b,observation_id_a=ra.observation_id,observation_id_b=rb.observation_id,
                dataset_a=ra.dataset,dataset_b=rb.dataset,distance_m=d,sar_time_difference_sec=dt,flag_same_mmsi=bool(sm[i,j]),flag_same_imo=bool(si[i,j]),flag_identifier_conflict=bool(conflict[i,j]),flag_strong_candidate=strong))
    return records

CAND_COLS=['scene_pair_id','scene_id_a','scene_id_b','observation_id_a','observation_id_b','dataset_a','dataset_b','distance_m','sar_time_difference_sec','flag_same_mmsi','flag_same_imo','flag_identifier_conflict','flag_strong_candidate']
geo=O[['observation_id','scene_id','dataset','sar_longitude','sar_latitude','sar_datetime_utc']].merge(identity[['observation_id','identity_mmsi','identity_imo']],on='observation_id',validate='one_to_one')
by_scene={k:g for k,g in geo.groupby('scene_id')}; candidates=[]; pair_summary=[]
for p in progress(df_scene_pairs.itertuples(index=False), total=len(df_scene_pairs), desc="Comparing acquisition product pairs"):
    a=by_scene.get(p.scene_id_a,geo.iloc[:0]); b=by_scene.get(p.scene_id_b,geo.iloc[:0])
    rec=pair_candidates(a,b,p); candidates.extend(rec)
    pair_summary.append(dict(scene_pair_id=p.scene_pair_id,scene_id_a=p.scene_id_a,scene_id_b=p.scene_id_b,observations_a=len(a),observations_b=len(b),candidate_count=len(rec)))
df_cross_product_candidates=pd.DataFrame(candidates,columns=CAND_COLS)
C=df_cross_product_candidates
C['flag_mutually_unique_strong']=False
strong=C.loc[C.flag_strong_candidate.eq(True)]
unique=~strong.duplicated(['scene_pair_id','observation_id_a'],keep=False)&~strong.duplicated(['scene_pair_id','observation_id_b'],keep=False)
C.loc[strong.index,'flag_mutually_unique_strong']=unique
C['candidate_status']='spatial_only_review'
C.loc[C.flag_same_mmsi.eq(True)|C.flag_same_imo.eq(True),'candidate_status']='identity_review'
C.loc[C.flag_identifier_conflict.eq(True),'candidate_status']='identifier_conflict_review'
C.loc[C.flag_strong_candidate.eq(True),'candidate_status']='ambiguous_strong_review'
C.loc[C.flag_mutually_unique_strong,'candidate_status']='mutually_unique_strong_candidate'
df_cross_product_pair_summary=pd.DataFrame(pair_summary,columns=['scene_pair_id','scene_id_a','scene_id_b','observations_a','observations_b','candidate_count'])
counts=C.groupby('scene_pair_id').agg(strong_candidates=('flag_strong_candidate','sum'),mutually_unique_candidates=('flag_mutually_unique_strong','sum')).reset_index()
df_cross_product_pair_summary=df_cross_product_pair_summary.merge(counts,on='scene_pair_id',how='left',validate='one_to_one')
for col in ['strong_candidates','mutually_unique_candidates']: df_cross_product_pair_summary[col]=df_cross_product_pair_summary[col].fillna(0).astype(int)
display(df_cross_product_pair_summary)
print(C.candidate_status.value_counts())

# Original notebook cell 15
canonical_uf=UnionFind(keys)
for r in C.loc[C.flag_mutually_unique_strong].itertuples(index=False): canonical_uf.union(r.observation_id_a,r.observation_id_b)
scene_of=O.set_index('observation_id').scene_id.to_dict()
canonical_records=[]
for members in canonical_uf.components():
    collision=len({scene_of[k] for k in members})!=len(members)
    component=stable_id('cross_product_component',members)
    gid=stable_id('canonical_candidate',members)
    for k in members:
        canonical_records.append(dict(observation_id=k,cross_product_component_id=component,canonical_observation_id=stable_id('canonical_candidate',[k]) if collision else gid,canonical_candidate_size=1 if collision else len(members),flag_canonical_component_conflict=collision))
df_canonical_observation_candidates=pd.DataFrame(canonical_records)
print('Candidate canonical groups:',df_canonical_observation_candidates.canonical_observation_id.nunique())
print('Observations in conflicting components:',df_canonical_observation_candidates.flag_canonical_component_conflict.sum())

# Original notebook cell 17
strict=UnionFind(keys); constraint_records=[]
def add_group(group,kind,evidence):
    ids=sorted(set(group));
    for k in ids[1:]:
        strict.union(ids[0],k)
        constraint_records.append(dict(observation_id_a=ids[0],observation_id_b=k,constraint_type=kind,evidence_id=evidence))
for g,frame in O.groupby('data_take_group_id'): add_group(frame.observation_id,'data_take',g)
for g,frame in identity.groupby('vessel_candidate_group_id'): add_group(frame.observation_id,'vessel_candidate',g)
for g,frame in df_exact_content_members.loc[df_exact_content_members.hash_kind.ne('low_information_gray')].groupby('hash_group_id'): add_group(frame.observation_id,'exact_content',g)
df_split_constraint_edges=pd.DataFrame(constraint_records,columns=['observation_id_a','observation_id_b','constraint_type','evidence_id'])
smap={}
for members in strict.components():
    gid=stable_id('strict',members)
    smap.update(dict.fromkeys(members,gid))
df_redundancy_groups=O[['observation_id','dataset','scene_id','data_take_group_id','ais_ship_type_group','mt_elaborated_type']].merge(df_vessel_identity[['observation_id','vessel_candidate_group_id','flag_has_identity_evidence','flag_identity_conflict']],on='observation_id',validate='one_to_one').merge(df_canonical_observation_candidates,on='observation_id',validate='one_to_one')
df_redundancy_groups['split_group_acquisition_id']=df_redundancy_groups.data_take_group_id
df_redundancy_groups['split_group_vessel_id']=df_redundancy_groups.vessel_candidate_group_id
df_redundancy_groups['split_group_id']=df_redundancy_groups.observation_id.map(smap)
GROUP_COLS=['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_vessel_id','split_group_id']
lookup=df_redundancy_groups[['observation_id',*GROUP_COLS]]
df_phase6_image_groups=I[['filepath','dataset','relative_path','observation_id']].merge(lookup,on='observation_id',validate='many_to_one')
df_phase6_uint8_groups=J[['filepath','dataset','relative_path','linked_observation_id','candidate_source_filepath']].rename(columns={'linked_observation_id':'observation_id'}).merge(lookup,on='observation_id',validate='many_to_one').merge(df_jpeg_content_audit[['filepath','content_status']],on='filepath',validate='one_to_one')
component_rows=[]; class_rows=[]
for scheme in ['split_group_acquisition_id','split_group_vessel_id','split_group_id']:
    sizes=df_redundancy_groups.groupby(scheme).size()
    component_rows.append(dict(scheme=scheme,groups=len(sizes),largest_group=int(sizes.max()),largest_fraction=float(sizes.max()/len(O)),singleton_groups=int(sizes.eq(1).sum()),groups_at_least_10=int(sizes.ge(10).sum())))
    for target in ['ais_ship_type_group','mt_elaborated_type']:
        for label,g in df_redundancy_groups.dropna(subset=[target]).groupby(target):
            counts=g.groupby(scheme).size()
            class_rows.append(dict(scheme=scheme,target=target,label=label,observation_count=len(g),independent_groups=len(counts),largest_group_class_fraction=float(counts.max()/len(g))))
df_split_group_summary=pd.DataFrame(component_rows)
df_split_class_support=pd.DataFrame(class_rows)
df_strict_component_summary=df_redundancy_groups.groupby('split_group_id').agg(observation_count=('observation_id','size'),scene_count=('scene_id','nunique'),data_take_count=('data_take_group_id','nunique'),vessel_candidate_count=('vessel_candidate_group_id','nunique'),dataset_count=('dataset','nunique')).reset_index().sort_values('observation_count',ascending=False)
display(df_split_group_summary); display(df_strict_component_summary.head(10))

# Original notebook cell 19
R=df_redundancy_groups; H=df_file_hash_audit; Q=df_jpeg_content_audit
source_group=df_phase6_image_groups.set_index('filepath').split_group_id
jpeg_same=df_phase6_uint8_groups.split_group_id.eq(df_phase6_uint8_groups.candidate_source_filepath.map(source_group))
checks=[('observations_preserved',len(R),len(O)),('unique_observation_ids',R.observation_id.nunique(),len(O)),
 ('source_file_group_rows',len(df_phase6_image_groups),len(I)),('jpeg_group_rows',len(df_phase6_uint8_groups),len(J)),
 ('unique_source_file_paths',df_phase6_image_groups.filepath.nunique(),len(I)),('unique_jpeg_paths',df_phase6_uint8_groups.filepath.nunique(),len(J)),
 ('file_audit_rows',len(H),len(I)+len(J)),('file_audit_ok',int(H.file_status.eq('ok').sum()),len(H)),
 ('grayscale_decodes_ok',int(H.gray_status.eq('ok').sum()),int(I.image_representation.eq('Patch_Uint8').sum())+len(J)),
 ('jpeg_comparison_rows',len(Q),len(J)),('jpeg_comparisons_assessable',int(Q.content_status.ne('unassessable').sum()),len(J)),
 ('scene_pairs_evaluated',len(df_cross_product_pair_summary),len(df_scene_pairs)),
 ('observations_with_all_group_ids',int(R[GROUP_COLS].notna().all(axis=1).sum()),len(O)),
 ('strict_constraint_violations',int((df_split_constraint_edges.observation_id_a.map(smap)!=df_split_constraint_edges.observation_id_b.map(smap)).sum()),0),
 ('jpeg_source_group_agreement',int(jpeg_same.sum()),len(J)),
 ('canonical_groups_with_repeated_scene',int(R.duplicated(['canonical_observation_id','scene_id']).sum()),0)]
df_phase6_readiness=pd.DataFrame(checks,columns=['check','observed','expected']);df_phase6_readiness['flag_matches_target']=df_phase6_readiness.observed.eq(df_phase6_readiness.expected)
metrics=[('jpeg_metadata_links',len(J)),('jpeg_exact_native_grayscale',int(Q.content_status.eq('exact_native_grayscale').sum())),('jpeg_high_native_similarity',int(Q.content_status.eq('high_native_similarity').sum())),('jpeg_resize_similarity_candidates',int(Q.content_status.eq('resize_similarity_candidate').sum())),('jpeg_low_information',int(Q.content_status.eq('low_information').sum())),('jpeg_other_review',int(Q.content_status.isin(['native_similarity_review','shape_mismatch_review','unassessable']).sum())),('cross_observation_byte_hash_groups',int(df_exact_content_groups.hash_kind.eq('bytes').sum())),('cross_observation_informative_gray_groups',int(df_exact_content_groups.hash_kind.eq('informative_gray').sum())),('cross_observation_low_information_gray_groups',int(df_exact_content_groups.hash_kind.eq('low_information_gray').sum())),('repeated_vessel_candidate_groups',int(df_vessel_groups.observation_count.gt(1).sum())),('identity_conflict_groups',int(df_vessel_groups.flag_identity_conflict.sum())),('identity_groups_spanning_data_takes',int(df_vessel_groups.data_take_count.gt(1).sum())),('identity_groups_spanning_partitions',int(df_vessel_groups.dataset_count.gt(1).sum())),('observations_without_accepted_identity',int((~identity.flag_has_identity_evidence).sum())),('mutually_unique_strong_cross_product_candidates',int(C.flag_mutually_unique_strong.sum())),('canonical_candidate_groups',R.canonical_observation_id.nunique()),('canonical_component_conflict_observations',int(R.flag_canonical_component_conflict.sum())),('strict_split_groups',R.split_group_id.nunique()),('largest_strict_group',int(R.groupby('split_group_id').size().max()))]
df_phase6_review_metrics=pd.DataFrame(metrics,columns=['metric','count'])
from opensarship.validation import reference_audit
df_redundancy_reference=reference_audit(_run_config, 'redundancy', dict(metrics), report_metrics=True)
df_file_audit_anomalies=H.loc[H.file_status.ne('ok')|H.gray_status.eq('unreadable')].copy()
df_jpeg_review=Q.loc[~Q.content_status.isin(['exact_native_grayscale','high_native_similarity'])].copy()
display(df_phase6_readiness); display(df_phase6_review_metrics)
print('Structural checks passed:',df_phase6_readiness.flag_matches_target.sum(),'/',len(df_phase6_readiness))

# Original notebook cell 21
PRIMARY=['df_file_hash_audit','df_jpeg_content_audit','df_exact_content_groups','df_exact_content_members','df_vessel_identity','df_vessel_groups','df_vessel_identity_edges','df_cross_product_candidates','df_canonical_observation_candidates','df_redundancy_groups','df_split_constraint_edges','df_phase6_image_groups','df_phase6_uint8_groups']
REPORTS=['df_file_audit_summary','df_jpeg_content_summary','df_cross_product_pair_summary','df_split_group_summary','df_split_class_support','df_strict_component_summary','df_phase6_readiness','df_phase6_review_metrics','df_file_audit_anomalies','df_jpeg_review']
PHASE6_TABLES={name:globals()[name] for name in PRIMARY+REPORTS}
PHASE6_TABLES["df_redundancy_reference"]=df_redundancy_reference
export_rows=[]
if _run_config.export_csv:
    for name,frame in PHASE6_TABLES.items():
        folder=PHASE6_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports'); folder.mkdir(exist_ok=True)
        path=folder/f'{name}.csv'
        export_df=frame.copy()
        for col in export_df.select_dtypes(include='object').columns:
            export_df[col]=export_df[col].map(lambda v:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,tuple,dict)) else v)
        export_df.to_csv(path,index=False,encoding='utf-8-sig')
        # Read all records without requiring CSV to preserve native datatypes.
        restored_csv=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert restored_csv.shape==frame.shape and list(restored_csv.columns)==list(frame.columns),name
        export_rows.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE6_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),size_bytes=path.stat().st_size,sha256=sha256_file(path)))
        del export_df,restored_csv
checkpoint=dict(phase=6,checkpoint_version='1.0',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE),phase3_checkpoint=str(PHASE3_CHECKPOINT_FILE),phase4_checkpoint=str(PHASE4_CHECKPOINT_FILE),phase5_checkpoint=str(PHASE5_CHECKPOINT_FILE),analysis_configuration=CONFIG,**parent_hashes,structural_ready=bool(df_phase6_readiness.flag_matches_target.all()),standalone_content_verified=False,cross_product_redundancy_verified=False,dataframes=PHASE6_TABLES)
checkpoint_path=PHASE6_OUTPUT_ROOT/'opensarship_redundancy.json.gz'
write_checkpoint(checkpoint,checkpoint_path,compression='gzip')
restored=read_checkpoint(checkpoint_path,compression='gzip')
for name,frame in PHASE6_TABLES.items(): pd.testing.assert_frame_equal(frame,restored['dataframes'][name],check_dtype=True,check_exact=True)
del restored
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=checkpoint_path.name,checkpoint_sha256=sha256_file(checkpoint_path),checkpoint_size_bytes=checkpoint_path.stat().st_size,exports=export_rows,readiness=df_phase6_readiness.to_dict('records'),review_metrics=df_phase6_review_metrics.to_dict('records'),csv_files_validated=len(export_rows),checkpoint_exact_matches=len(PHASE6_TABLES))
with (PHASE6_OUTPUT_ROOT/'export_manifest.json').open('w',encoding='utf-8') as stream: json.dump(manifest,stream,indent=2,ensure_ascii=False)
print(f'Validated CSV exports: {len(export_rows)}; exact checkpoint matches: {len(PHASE6_TABLES)}')
print(f'Compressed checkpoint: {checkpoint_path.stat().st_size/1024**2:.2f} MiB')
print('Output:',PHASE6_OUTPUT_ROOT)
print('Ready for redundancy analysis review' if checkpoint['structural_ready'] else 'Structural validation failed: review reports before advancing')
