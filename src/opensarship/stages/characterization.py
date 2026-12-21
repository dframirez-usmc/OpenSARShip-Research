"""Migrated research stage: characterization.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_08_Image_Characterization_v2(1).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
import hashlib, json
import pandas as pd
from opensarship.runtime import image_error, ordered_map, display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)

def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            digest.update(chunk)
    return digest.hexdigest()

phase2 = read_checkpoint(PHASE2_CHECKPOINT_FILE, names=[])
assert phase2['phase'] == 2
configuration = phase2['configuration']
CODE_ROOT = Path(configuration['code_root'])
DATA_ROOT = Path(configuration['data_root'])
OUTPUT_ROOT = Path(configuration['output_root'])
DATASET_PATHS = {k: Path(v) for k,v in configuration['dataset_paths'].items()}
PHASE3_CHECKPOINT_FILE = OUTPUT_ROOT / 'xml_audit' / 'opensarship_xml_audit.json.gz'
PHASE4_CHECKPOINT_FILE = OUTPUT_ROOT / 'metadata' / 'opensarship_metadata.json.gz'
phase3 = read_checkpoint(PHASE3_CHECKPOINT_FILE, names=['df_phase3_readiness'])
phase4 = read_checkpoint(PHASE4_CHECKPOINT_FILE, names=['df_phase4_readiness'])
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
for phase_number in (5,6,7):
    path=_run_config.checkpoint(phase_number)
    needed = [f'df_phase{phase_number}_readiness']
    if phase_number == 7:
        needed.extend(['df_compiled', 'df_compiled_images'])
    checkpoint=read_checkpoint(path, names=needed)
    assert checkpoint['phase']==phase_number and checkpoint['checkpoint_version']=='1.0'
    assert all(checkpoint[k]==v for k,v in parent_hashes.items()), f'Phase {phase_number} lineage mismatch'
    assert checkpoint['structural_ready'] and checkpoint['dataframes'][f'df_phase{phase_number}_readiness']['flag_matches_target'].all()
    parent_hashes[f'phase{phase_number}_sha256']=sha256_file(path)
    globals()[f'PHASE{phase_number}_CHECKPOINT_FILE']=path
    globals()[f'phase{phase_number}']=checkpoint
    for name,frame in checkpoint['dataframes'].items(): globals()[name]=frame


from io import BytesIO
import struct
import tifffile
from PIL import Image, ImageOps, ImageDraw
PHASE8_OUTPUT_ROOT=OUTPUT_ROOT/'characterization'
PHASE8_OUTPUT_ROOT.mkdir(parents=True,exist_ok=True)
CONFIG=dict(progress_every=5000,max_array_values=100_000_000,max_file_bytes=256*1024**2,
            tiny_area_px=16,low_gray_std=2.0,review_pearson_min=0.95,review_affine_nmae_max=0.04,
            max_review_examples=6)
M=df_compiled_images
O=df_compiled
assert M.image_id.is_unique and M.filepath.is_unique and O.observation_id.is_unique
assert M[['image_id','filepath','observation_id','file_sha256']].notna().all().all()
assert set(M.observation_id)==set(O.observation_id)
assert M.source_image_id.isin(M.image_id).all()
assert M.image_representation.isin(['Patch','Patch_Cal','Patch_RGB','Patch_Uint8','Standalone_Uint8']).all()
print('Checkpoint lineage verified.')
print(f'Observations: {len(O):,}')
print(f'Physical images: {len(M):,}')
print('tifffile:',tifffile.__version__)
print('Pillow:',Image.__version__)

# Original notebook cell 4
def read_verified(row):
    path=Path(row.filepath)
    before=path.stat()
    if before.st_size>CONFIG['max_file_bytes']: raise ValueError('configured file byte limit exceeded')
    raw=path.read_bytes()
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns): raise ValueError('file changed during read')
    if hashlib.sha256(raw).hexdigest()!=row.file_sha256: raise ValueError('SHA-256 differs from compiled dataset; source changed')
    return raw

def decode_native(raw,suffix):
    info={}
    # Route by file signature, not the filename suffix. OSS-1 Patch_RGB
    # contains PNG data under .tif names. Preserve native TIFF precision.
    tiff_signatures = (b'II\x2a\x00', b'MM\x00\x2a', b'II\x2b\x00', b'MM\x00\x2b')
    if raw.startswith(tiff_signatures):
        with tifffile.TiffFile(BytesIO(raw)) as t:
            series=list(t.series)
            if not series: raise ValueError('TIFF has no series')
            info.update(image_format='TIFF',native_series_count=len(series),native_page_count=len(t.pages),
                        native_axes=';'.join(s.axes for s in series),native_shape_json=json.dumps([list(s.shape) for s in series]),
                        native_dtype=';'.join(sorted({str(s.dtype) for s in series})),
                        native_photometric=str(t.pages[0].photometric.name) if t.pages[0].photometric is not None else None,
                        native_compression=str(t.pages[0].compression.name),native_mode=None)
            if sum(int(np.prod(s.shape,dtype=np.int64)) for s in series)>CONFIG['max_array_values']: raise ValueError('configured array size limit exceeded')
            if len(series)>1:
                if all(s.axes=='YX' and s.shape==series[0].shape and s.dtype==series[0].dtype for s in series):
                    a=np.stack([s.asarray() for s in series],axis=-1); layout='homogeneous_yx_series_stack'
                else:
                    # Decode every series to confirm readability but do not combine incompatible layouts.
                    for s in series: s.asarray()
                    return None,dict(info,layout_status='unresolved_multiple_series')
            else:
                s=series[0]; a=s.asarray(); axes=s.axes
                if axes=='YX' and a.ndim==2: a=a[...,None]; layout='yx_single_sample'
                elif a.ndim==3 and len(axes)==3 and axes.count('Y')==axes.count('X')==1:
                    other=next(k for k in range(3) if axes[k] not in 'YX')
                    axis=axes[other]
                    if axis in 'SC': layout='explicit_sample_axis_'+axis
                    elif axis in 'QI' and len(s.pages)==a.shape[other]: layout='page_stack_'+axis
                    else: return None,dict(info,layout_status='unresolved_axis_'+axis)
                    a=np.moveaxis(a,(axes.index('Y'),axes.index('X'),other),(0,1,2))
                else: return None,dict(info,layout_status='unresolved_axes')
    else:
        with Image.open(BytesIO(raw)) as im:
            info.update(image_format=im.format,native_series_count=1,native_page_count=getattr(im,'n_frames',1),native_mode=im.mode,native_photometric=None,native_compression=None)
            if im.width*im.height*max(1,len(im.getbands()))>CONFIG['max_array_values']: raise ValueError('configured array size limit exceeded')
            if getattr(im,'n_frames',1)!=1: raise ValueError('unexpected multi-frame visual file')
            if im.mode=='P': im=im.convert('RGB'); layout='palette_to_rgb'
            else: layout='pillow_native'
            a=np.array(im); info.update(native_axes='YX' if a.ndim==2 else 'YXS',native_shape_json=json.dumps([list(a.shape)]),native_dtype=str(a.dtype))
            if a.ndim==2: a=a[...,None]
    if a.ndim!=3 or not all(a.shape): return None,dict(info,layout_status='unresolved_array_shape')
    if a.dtype.kind not in 'buifc': return None,dict(info,layout_status='unsupported_numeric_dtype')
    return a,dict(info,layout_status=layout)

def scalar_stats(a):
    a=np.asarray(a); finite=np.isfinite(a); v=a[finite].astype(np.float64,copy=False)
    d=dict(value_count=a.size,finite_count=int(finite.sum()),nonfinite_count=int((~finite).sum()),zero_count=int(np.count_nonzero(v==0)),negative_count=int(np.count_nonzero(v<0)))
    d.update({k:np.nan for k in ['min','max','mean','std','p01','p05','p50','p95','p99','p99_minus_p01','unique_count']})
    if v.size:
        q=np.percentile(v,[1,5,50,95,99]); d.update(min=float(v.min()),max=float(v.max()),mean=float(v.mean()),std=float(v.std()),p01=q[0],p05=q[1],p50=q[2],p95=q[3],p99=q[4],p99_minus_p01=q[4]-q[0],unique_count=int(np.unique(v).size))
    return d

def native_stats(a):
    out=[]
    for k in range(a.shape[-1]):
        band=a[...,k]
        if np.iscomplexobj(band):
            # A complex value is valid only when both components are finite.
            valid=np.isfinite(band); z=np.where(valid,band,np.nan+1j*np.nan)
            components=[('complex_magnitude',np.abs(z)),('complex_real',z.real),('complex_imag',z.imag)]
        else: components=[('stored_scalar',band)]
        for name,values in components: out.append(dict(channel_index=k,statistic_component=name,**scalar_stats(values)))
    return out

def gray_from_bytes(raw):
    with Image.open(BytesIO(raw)) as im:
        if im.mode not in ('L','RGB','RGBA','P','1','LA','CMYK','YCbCr'): raise ValueError('unsupported redundancy analysis grayscale mode '+im.mode)
        return np.asarray(im.convert('L'),dtype=np.uint8).copy()

def gray_digest(a):
    return hashlib.sha256(struct.pack('>QQ',*a.shape)+a.tobytes()).hexdigest()

# Deterministic helper tests, including float and complex TIFF data, separate sample axes and single pixels.
for a,axes in [(np.arange(24,dtype=np.float32).reshape(3,8),'YX'),(np.ones((4,3,8),np.float32),'SYX'),(np.ones((3,8),np.complex64)*(2+3j),'YX')]:
    buf=BytesIO(); tifffile.imwrite(buf,a,metadata={'axes':axes},photometric='minisblack')
    dec,info=decode_native(buf.getvalue(),'.tif'); assert dec is not None and dec.dtype==a.dtype
    assert dec.shape[:2]==(3,8)
assert scalar_stats(np.array([0.,1.,np.nan]))['finite_count']==2
assert scalar_stats(np.array([0.]))['std']==0
# Regression test: PNG stored under a .tif filename.
buf=BytesIO()
png_pixels=np.arange(60,dtype=np.uint8).reshape(4,5,3)
Image.fromarray(png_pixels).save(buf,format='PNG')
decoded,info=decode_native(buf.getvalue(),'.tif')
assert info['image_format']=='PNG' and np.array_equal(decoded,png_pixels)
# TIFF with misleading non-TIFF suffix must still retain float32.
buf=BytesIO()
original=np.arange(24,dtype=np.float32).reshape(3,8)
tifffile.imwrite(buf,original)
decoded,info=decode_native(buf.getvalue(),'.png')
assert info['image_format']=='TIFF' and decoded.dtype==original.dtype
assert np.array_equal(decoded[...,0],original)
print('Native decoder helper tests passed (including mislabeled PNG and TIFF).')

# Original notebook cell 6
expected_pol=O.set_index('observation_id')['expected_polarization_count'].to_dict()
def characterize(row):
    channels = []
    rec=dict(image_id=row.image_id,observation_id=row.observation_id,dataset=row.dataset,source_dataset=row.source_dataset,product_type=row.product_type,image_representation=row.image_representation,resolved_polarization=row.resolved_polarization,filepath=row.filepath,source_image_id=row.source_image_id,content_status=row.content_status,
             source_hash_status='not_verified',decode_status='not_decoded',layout_status='not_evaluated',error=None,gray_replay_status='not_requested',band_count_status='not_applicable',expected_native_channels=None)
    try:
        raw=read_verified(row); rec['source_hash_status']='match'
        a,info=decode_native(raw,Path(row.filepath).suffix); rec.update(info); rec['decode_status']='ok'
        if a is not None:
            h,w,c=a.shape; st=native_stats(a)
            for v in st: channels.append(dict(image_id=row.image_id,**v))
            main=[v for v in st if v['statistic_component'] in ('stored_scalar','complex_magnitude')]
            finite=sum(v['finite_count'] for v in main); total=sum(v['value_count'] for v in main)
            rec.update(image_width_px=w,image_height_px=h,image_channel_count=c,image_area_px=w*h,image_aspect_ratio=w/h,
                       array_dtype=str(a.dtype),flag_complex_array=bool(np.iscomplexobj(a)),finite_value_count=finite,native_value_count=total,
                       zero_value_count=sum(v['zero_count'] for v in main),nonfinite_value_count=total-finite,
                       flag_all_channels_constant=all(v['finite_count']>0 and v['std']==0 for v in main),
                       flag_all_zero=finite==total and sum(v['zero_count'] for v in main)==total,
                       mean_channel_p99_minus_p01=float(np.mean([v['p99_minus_p01'] for v in main])),
                       flag_single_pixel=w*h==1,flag_single_pixel_axis=min(w,h)==1,flag_non_square=w!=h,flag_tiny_image=w*h<CONFIG['tiny_area_px'])
            if row.image_representation in ('Patch','Patch_Cal'):
                pol=int(expected_pol[row.observation_id]); complex_a=np.iscomplexobj(a)
                expected=pol*(2 if row.image_representation=='Patch' and row.product_type=='SLC' and not complex_a else 1)
                rec['expected_native_channels']=expected
                complex_allowed=row.image_representation=='Patch' and row.product_type=='SLC'
                rec['band_count_status']='match' if c==expected and (not complex_a or complex_allowed) else 'review'
                rec['numerical_dtype_status']='float_or_complex' if a.dtype.kind in 'fc' else 'review_non_float'
        if row.image_representation in ('Patch_Uint8','Standalone_Uint8'):
            g=gray_from_bytes(raw); rec.update(gray_replay_status='match' if gray_digest(g)==row.gray_sha256 else 'mismatch',
                native_gray_mean=float(g.mean()),native_gray_std=float(g.std()),native_gray_unique=int(np.unique(g).size),
                flag_gray_low_information=g.size<CONFIG['tiny_area_px'] or g.std()<CONFIG['low_gray_std'])
    except Exception as exc:
        rec['error']=f'{type(exc).__name__}: {image_error(exc)}'
        if rec['source_hash_status']!='match': rec['source_hash_status']='failed'
        if rec['decode_status']!='ok': rec['decode_status']='failed'
        if row.image_representation in ('Patch_Uint8','Standalone_Uint8') and rec['gray_replay_status']=='not_requested': rec['gray_replay_status']='failed'
    return rec, channels


records=[]; channel_records=[]
for rec,channels in progress(ordered_map(characterize, M.itertuples(index=False)),
                             total=len(M), desc="Decoding and characterizing images"):
    records.append(rec)
    channel_records.extend(channels)
# Stable columns even if every decode fails.
char_cols=['image_id','observation_id','dataset','source_dataset','product_type','image_representation','resolved_polarization','filepath','source_image_id','content_status','source_hash_status','decode_status','layout_status','error','gray_replay_status','band_count_status','numerical_dtype_status','expected_native_channels','image_format','native_series_count','native_page_count','native_axes','native_shape_json','native_dtype','native_photometric','native_compression','native_mode','image_width_px','image_height_px','image_channel_count','image_area_px','image_aspect_ratio','array_dtype','flag_complex_array','finite_value_count','native_value_count','zero_value_count','nonfinite_value_count','flag_all_channels_constant','flag_all_zero','mean_channel_p99_minus_p01','flag_single_pixel','flag_single_pixel_axis','flag_non_square','flag_tiny_image','native_gray_mean','native_gray_std','native_gray_unique','flag_gray_low_information']
df_image_characteristics=pd.DataFrame(records).reindex(columns=char_cols)
stat_cols=list(scalar_stats(np.array([0])).keys())
df_image_channel_statistics=pd.DataFrame(channel_records).reindex(columns=['image_id','channel_index','statistic_component',*stat_cols])
for c in ['image_width_px','image_height_px','image_channel_count','image_area_px','native_value_count','finite_value_count','nonfinite_value_count','zero_value_count','expected_native_channels']:
    df_image_characteristics[c]=pd.to_numeric(df_image_characteristics[c],errors='coerce').astype('Int64')
for c in [k for k in char_cols if k.startswith('flag_')]: df_image_characteristics[c]=df_image_characteristics[c].astype('boolean')
C=df_image_characteristics
C['flag_layout_resolved']=C.image_width_px.notna() & C.image_height_px.notna() & C.image_channel_count.notna()
print('Native decoding:',C.decode_status.value_counts().to_dict())
print('Resolved layouts:',int(C.flag_layout_resolved.sum()))
print('Numerical band-count checks:',C.band_count_status.value_counts().to_dict())

# Original notebook cell 8
geo_cols=['observation_id','derived_xml_chip_width_extent_px','derived_xml_chip_height_extent_px','derived_expected_chip_side_extent_px','range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_srgr_flag','sar_incidence_angle_deg','sar_head_x','sar_head_y','sar_tail_x','sar_tail_y','sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_width_extreme_m']
G=C.merge(O[geo_cols],on='observation_id',how='left',validate='many_to_one')
assert len(G)==len(C)
w=G.image_width_px; h=G.image_height_px; x=G.derived_xml_chip_width_extent_px; y=G.derived_xml_chip_height_extent_px
G['xml_shape_status']='unassessable'
valid=w.notna()&h.notna()&x.notna()&y.notna()
G.loc[valid,'xml_shape_status']='different'
G.loc[valid&w.eq(x)&h.eq(y),'xml_shape_status']='extent'
G.loc[valid&w.eq(x+1)&h.eq(y+1),'xml_shape_status']='extent_plus_one'
patch=C.loc[C.image_representation.eq('Patch'),['observation_id','image_width_px','image_height_px']].rename(columns={'image_width_px':'patch_width_px','image_height_px':'patch_height_px'})
assert patch.observation_id.is_unique
G=G.merge(patch,on='observation_id',how='left',validate='many_to_one')
G['flag_patch_shape_match']=(G.image_width_px.eq(G.patch_width_px)&G.image_height_px.eq(G.patch_height_px)).astype('boolean')
source=C.set_index('image_id')
G['source_native_width_px']=G.source_image_id.map(source.image_width_px).astype('Int64')
G['source_native_height_px']=G.source_image_id.map(source.image_height_px).astype('Int64')
G['flag_source_native_shape_match']=(G.image_width_px.eq(G.source_native_width_px)&G.image_height_px.eq(G.source_native_height_px)).astype('boolean')
# Native sampling and local flat-ground projection, not spatial resolution.
def ground_spacing(frame):
    s=pd.to_numeric(frame.range_pixel_spacing_m,errors='coerce').astype('Float64'); inc=pd.to_numeric(frame.sar_incidence_angle_deg,errors='coerce').astype('Float64')
    sin=np.sin(np.deg2rad(inc.to_numpy(dtype=float,na_value=np.nan)))
    out=pd.Series(np.nan,index=frame.index,dtype='Float64')
    grd=frame.product_type.eq('GRD')&frame.metadata_srgr_flag.eq(1)&s.gt(0)
    slc=frame.product_type.eq('SLC')&frame.metadata_srgr_flag.eq(0)&s.gt(0)&inc.gt(0)&inc.lt(90)
    out.loc[grd]=s.loc[grd]; out.loc[slc]=s.loc[slc]/sin[slc.fillna(False).to_numpy(dtype=bool)]
    return out
G['conditional_ground_range_spacing_m']=ground_spacing(G)
physical=(~G.image_representation.eq('Standalone_Uint8')&G.xml_shape_status.isin(['extent','extent_plus_one'])&G.flag_patch_shape_match.fillna(False)&G.conditional_ground_range_spacing_m.gt(0)&G.azimuth_pixel_spacing_m.gt(0)).fillna(False)
G['flag_nominal_coverage_assessable']=physical
G['conditional_ground_range_coverage_m']=(G.image_width_px*G.conditional_ground_range_spacing_m).where(physical)
G['conditional_azimuth_coverage_m']=(G.image_height_px*G.azimuth_pixel_spacing_m).where(physical)
# Report observation-level head/tail projected separation, separately from physical ship truth.
P=O[['observation_id','dataset','product_type',*geo_cols[1:]]].copy()
P['conditional_ground_range_spacing_m']=ground_spacing(P)
P['conditional_native_sampling_ratio']=P.azimuth_pixel_spacing_m/P.range_pixel_spacing_m
P['conditional_ground_sampling_ratio']=P.azimuth_pixel_spacing_m/P.conditional_ground_range_spacing_m
P['derived_head_tail_dx_px']=(P.sar_head_x-P.sar_tail_x).abs(); P['derived_head_tail_dy_px']=(P.sar_head_y-P.sar_tail_y).abs()
P['conditional_head_tail_ground_length_m']=np.hypot((P.derived_head_tail_dx_px*P.conditional_ground_range_spacing_m).astype('Float64'),(P.derived_head_tail_dy_px*P.azimuth_pixel_spacing_m).astype('Float64'))
P['conditional_head_tail_minus_manual_m']=P.conditional_head_tail_ground_length_m-P.sar_manual_length_m
P['conditional_head_tail_abs_error_m']=P.conditional_head_tail_minus_manual_m.abs()
df_observation_sampling_geometry=P
# Retain geometry diagnostics as a separate keyed table, not duplicate all metadata.
df_image_geometry=G[['image_id','observation_id','dataset','source_dataset','product_type','image_representation','resolved_polarization','filepath','source_image_id','image_width_px','image_height_px','image_area_px','patch_width_px','patch_height_px','source_native_width_px','source_native_height_px','xml_shape_status','flag_patch_shape_match','flag_source_native_shape_match','derived_xml_chip_width_extent_px','derived_xml_chip_height_extent_px','conditional_ground_range_spacing_m','flag_nominal_coverage_assessable','conditional_ground_range_coverage_m','conditional_azimuth_coverage_m']].copy()
df_geometry_characterization_summary=(G.groupby(['source_dataset','product_type','image_representation','xml_shape_status'],dropna=False).agg(files=('image_id','size'),observations=('observation_id','nunique'),patch_shape_matches=('flag_patch_shape_match','sum'),nominal_coverage_assessable=('flag_nominal_coverage_assessable','sum')).reset_index())
display(df_geometry_characterization_summary)

# Original notebook cell 10
def affine_metrics(source,target):
    if source.shape!=target.shape or source.size<CONFIG['tiny_area_px']: return None
    x=source.astype(np.float64).ravel(); y=target.astype(np.float64).ravel()
    if x.std()<CONFIG['low_gray_std'] or y.std()<CONFIG['low_gray_std']: return None
    xc=x-x.mean(); yc=y-y.mean(); gain=float(np.dot(xc,yc)/np.dot(xc,xc)); offset=float(y.mean()-gain*x.mean())
    corr=float(np.dot(xc,yc)/(np.linalg.norm(xc)*np.linalg.norm(yc)))
    pred=np.clip(gain*x+offset,0,255)
    return dict(pearson_r=corr,gain=gain,offset=offset,affine_nmae=float(np.abs(pred-y).mean()/255),native_nmae=float(np.abs(x-y).mean()/255))

def supported_fit(d): return d is not None and d['gain']>0 and d['pearson_r']>=CONFIG['review_pearson_min'] and d['affine_nmae']<=CONFIG['review_affine_nmae_max']

def orientations(a):
    for k in range(4):
        b=np.rot90(a,k); yield f'rot{k*90}',b
        yield f'rot{k*90}_flip_lr',np.fliplr(b)

lookup=M.set_index('image_id',drop=False)
pol_lookup={k:list(g.itertuples(index=False)) for k,g in M.loc[M.image_representation.eq('Patch_Uint8')].groupby('observation_id')}
review=M.loc[M.image_representation.eq('Standalone_Uint8')&~M.flag_content_supported_native.fillna(False)]
rr=[]
for n,row in enumerate(progress(review.itertuples(index=False), total=len(review), desc="Reviewing JPEG differences"),1):
    d=dict(image_id=row.image_id,observation_id=row.observation_id,source_image_id=row.source_image_id,source_dataset=row.source_dataset,product_type=row.product_type,resolved_polarization=row.resolved_polarization,phase6_content_status=row.content_status,diagnostic_status='unassessable',error=None)
    try:
        # Verify bytes again for this separate pass; no mutable cached image inputs.
        b=gray_from_bytes(read_verified(row)); src=lookup.loc[row.source_image_id]; a=gray_from_bytes(read_verified(src))
        d['flag_review_native_shape_match']=a.shape==b.shape
        if min(a.size,b.size)<CONFIG['tiny_area_px'] or min(a.std(),b.std())<CONFIG['low_gray_std']:
            d['diagnostic_status']='low_information'
        else:
            base=affine_metrics(a,b)
            if base: d.update({f'identity_{k}':v for k,v in base.items()})
            candidates=[(name,z) for name,t in orientations(a) if (z:=affine_metrics(t,b)) is not None]
            best=min(candidates,key=lambda item:(not supported_fit(item[1]),item[1]['affine_nmae'],-item[1]['pearson_r'])) if candidates else None
            if best: d.update(best_orientation=best[0],**{f'best_orientation_{k}':v for k,v in best[1].items()})
            alternatives=[]
            for alt in pol_lookup.get(row.observation_id,[]):
                if alt.image_id==row.source_image_id: continue
                ar=gray_from_bytes(read_verified(alt)); v=affine_metrics(ar,b)
                if v: alternatives.append((alt.resolved_polarization,alt.image_id,v))
            alt=min(alternatives,key=lambda item:(not supported_fit(item[2]),item[2]['affine_nmae'],-item[2]['pearson_r'])) if alternatives else None
            if alt: d.update(alternate_polarization=alt[0],alternate_image_id=alt[1],**{f'alternate_{k}':v for k,v in alt[2].items()})
            if supported_fit(base): d['diagnostic_status']='identity_affine_supported'
            elif best and supported_fit(best[1]): d['diagnostic_status']='orientation_affine_candidate'
            elif alt and supported_fit(alt[2]): d['diagnostic_status']='alternate_polarization_candidate'
            elif a.shape!=b.shape: d['diagnostic_status']='shape_mismatch_unresolved'
            else: d['diagnostic_status']='native_difference_unresolved'
    except Exception as exc: d['error']=f'{type(exc).__name__}: {image_error(exc)}'
    rr.append(d)
review_cols=['image_id','observation_id','source_image_id','source_dataset','product_type','resolved_polarization','phase6_content_status','diagnostic_status','error','flag_review_native_shape_match','best_orientation','alternate_polarization','alternate_image_id']+[f'{prefix}_{k}' for prefix in ['identity','best_orientation','alternate'] for k in ['pearson_r','gain','offset','affine_nmae','native_nmae']]
df_jpeg_characterization_review=pd.DataFrame(rr).reindex(columns=review_cols)
df_jpeg_characterization_summary=df_jpeg_characterization_review.groupby(['source_dataset','product_type','resolved_polarization','phase6_content_status','diagnostic_status'],dropna=False).size().rename('files').reset_index()
display(df_jpeg_characterization_summary)

# Original notebook cell 12
keys=['source_dataset','product_type','image_representation','resolved_polarization']
df_image_characterization_summary=C.groupby(keys,dropna=False).agg(files=('image_id','size'),observations=('observation_id','nunique'),decoded=('decode_status',lambda s:int(s.eq('ok').sum())),resolved_layouts=('flag_layout_resolved','sum'),single_pixel=('flag_single_pixel','sum'),single_pixel_axis=('flag_single_pixel_axis','sum'),non_square=('flag_non_square','sum'),tiny=('flag_tiny_image','sum'),constant=('flag_all_channels_constant','sum'),all_zero=('flag_all_zero','sum'),nonfinite_files=('nonfinite_value_count',lambda s:int(s.gt(0).sum())),width_min=('image_width_px','min'),width_median=('image_width_px','median'),width_max=('image_width_px','max'),height_min=('image_height_px','min'),height_median=('image_height_px','median'),height_max=('image_height_px','max'),area_median=('image_area_px','median')).reset_index()
df_native_layout_summary=C.groupby(['source_dataset','product_type','image_representation','native_dtype','native_axes','layout_status','image_channel_count','band_count_status'],dropna=False).size().rename('files').reset_index()
S=df_image_channel_statistics.merge(C[['image_id','source_dataset','product_type','image_representation','array_dtype']],on='image_id',how='left',validate='many_to_one')
df_radiometry_summary=S.groupby(['source_dataset','product_type','image_representation','array_dtype','channel_index','statistic_component'],dropna=False).agg(channel_records=('image_id','size'),finite_values=('finite_count','sum'),nonfinite_values=('nonfinite_count','sum'),zero_values=('zero_count','sum'),negative_values=('negative_count','sum'),median_channel_mean=('mean','median'),median_channel_std=('std','median'),median_p01=('p01','median'),median_p50=('p50','median'),median_p99=('p99','median'),median_p99_minus_p01=('p99_minus_p01','median')).reset_index()
# All anomalous files remain present, with nullable flags for unavailable statistics.
anomaly=(~C.source_hash_status.eq('match')|~C.decode_status.eq('ok')|~C.flag_layout_resolved|C.error.notna()|C.gray_replay_status.isin(['failed','mismatch'])|C.band_count_status.eq('review')|C.numerical_dtype_status.eq('review_non_float')|C.flag_tiny_image.fillna(False)|C.flag_single_pixel_axis.fillna(False)|C.flag_non_square.fillna(False)|C.flag_all_channels_constant.fillna(False)|C.nonfinite_value_count.gt(0).fillna(False)|G.xml_shape_status.eq('different')|G.flag_patch_shape_match.eq(False).fillna(False))
# G was left-joined with unique keys; ensure row alignment before selecting.
assert G.image_id.tolist()==C.image_id.tolist()
df_image_characterization_anomalies=C.loc[anomaly].merge(G[['image_id','xml_shape_status','flag_patch_shape_match','derived_xml_chip_width_extent_px','derived_xml_chip_height_extent_px']],on='image_id',validate='one_to_one')
# Observation-level aggregates: do not weight observations with more file representations.
df_observation_image_characteristics=C.groupby('observation_id').agg(image_files=('image_id','size'),decoded_files=('decode_status',lambda s:int(s.eq('ok').sum())),resolved_layout_files=('flag_layout_resolved','sum'),tiny_files=('flag_tiny_image','sum'),single_pixel_files=('flag_single_pixel','sum'),non_square_files=('flag_non_square','sum'),constant_files=('flag_all_channels_constant','sum'),nonfinite_files=('nonfinite_value_count',lambda s:int(s.gt(0).sum())),minimum_image_area_px=('image_area_px','min'),maximum_image_area_px=('image_area_px','max')).reset_index()
df_observation_image_characteristics=df_observation_image_characteristics.merge(patch,on='observation_id',validate='one_to_one')
# Preserve representation-specific dimension slots using the same keys as compiled dataset paths.
slots=C.copy(); slots['geometry_slot']=slots.image_representation.str.lower()+np.where(slots.image_representation.isin(['Patch','Patch_Cal']),'','_'+slots.resolved_polarization.fillna('unknown').str.lower())
assert not slots.duplicated(['observation_id','geometry_slot']).any()
wide=slots.pivot(index='observation_id',columns='geometry_slot',values=['image_width_px','image_height_px','image_channel_count'])
expected_slots=['patch','patch_cal']+[f'{rep}_{pol}' for rep in ['patch_rgb','patch_uint8','standalone_uint8'] for pol in ['vv','vh','hh','hv']]
wide=wide.reindex(columns=pd.MultiIndex.from_product([['image_width_px','image_height_px','image_channel_count'],expected_slots],names=wide.columns.names))
wide.columns=[f'{metric}_{slot}' for metric,slot in wide.columns]
df_observation_image_characteristics=df_observation_image_characteristics.merge(wide.reset_index(),on='observation_id',validate='one_to_one')
# Sampling summaries retain the distinction between a pixel's spacing and resolution.
df_sampling_geometry_summary=P.groupby(['dataset','product_type']).agg(observations=('observation_id','size'),range_spacing_min=('range_pixel_spacing_m','min'),range_spacing_median=('range_pixel_spacing_m','median'),range_spacing_max=('range_pixel_spacing_m','max'),azimuth_spacing_min=('azimuth_pixel_spacing_m','min'),azimuth_spacing_median=('azimuth_pixel_spacing_m','median'),azimuth_spacing_max=('azimuth_pixel_spacing_m','max'),ground_spacing_median=('conditional_ground_range_spacing_m','median'),projected_length_assessable=('conditional_head_tail_ground_length_m','count'),median_abs_error_to_manual_m=('conditional_head_tail_abs_error_m','median'),mean_abs_error_to_manual_m=('conditional_head_tail_abs_error_m','mean')).reset_index()
display(df_image_characterization_summary); display(df_native_layout_summary); display(df_sampling_geometry_summary)

# Original notebook cell 14
D=O[['observation_id','dataset','product_type','derived_expected_chip_side_extent_px','sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_width_extreme_m']].merge(patch,on='observation_id',validate='one_to_one')
D['patch_area_px']=D.patch_width_px*D.patch_height_px
corr_rows=[]
for (dataset,product),g in list(D.groupby(['dataset','product_type']))+[(('ALL','ALL'),D)]:
    for predictor in ['patch_width_px','patch_height_px','patch_area_px','derived_expected_chip_side_extent_px']:
        for target in ['sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_width_extreme_m']:
            v=g[[predictor,target]].astype('float64').replace([np.inf,-np.inf],np.nan).dropna(); x=v[predictor]; y=v[target]
            ok=len(v)>1 and x.nunique()>1 and y.nunique()>1
            corr_rows.append(dict(dataset=dataset,product_type=product,predictor=predictor,target=target,comparable_observations=len(v),pearson_r=x.corr(y) if ok else np.nan,spearman_r=x.rank().corr(y.rank()) if ok else np.nan))
df_crop_target_correlation=pd.DataFrame(corr_rows)
display(df_crop_target_correlation.loc[df_crop_target_correlation.dataset.eq('ALL')])
examples=C.loc[C.image_representation.isin(['Patch_Uint8','Standalone_Uint8'])&C.flag_layout_resolved&(C.flag_single_pixel.fillna(False)|C.flag_non_square.fillna(False)|C.flag_tiny_image.fillna(False))].sort_values(['image_area_px','image_id']).head(CONFIG['max_review_examples'])
if len(examples):
    canvas=Image.new('RGB',(600,150*len(examples)), 'white'); draw=ImageDraw.Draw(canvas)
    for k,r in enumerate(examples.itertuples(index=False)):
        try:
            im=Image.fromarray(gray_from_bytes(read_verified(lookup.loc[r.image_id]))).convert('RGB')
            scale=min(125/im.width,125/im.height); im=im.resize((max(1,round(im.width*scale)),max(1,round(im.height*scale))),getattr(Image,'Resampling',Image).NEAREST)
            canvas.paste(im,(8,k*150+8)); draw.rectangle((7,k*150+7,8+im.width,k*150+8+im.height),outline='black',width=1); draw.text((145,k*150+15),f'{r.image_representation} | {r.product_type} | {r.resolved_polarization}',fill='black'); draw.text((145,k*150+36),f'Native {r.image_width_px} x {r.image_height_px} pixels',fill='black'); draw.text((145,k*150+57),str(r.image_id)[:48],fill='black')
        except Exception as exc: print('Preview skipped:',r.image_id,exc)
    display(canvas)

# Original notebook cell 16
# Validate coverage and statistics cardinality. Complex records have three statistics components per channel.
resolved=C.loc[C.flag_layout_resolved]
expected_stats=int((resolved.image_channel_count*(1+2*resolved.flag_complex_array.fillna(False).astype(int))).sum())
checks=[('image_records',len(C),len(M)),('unique_image_ids',C.image_id.nunique(),len(M)),('catalog_key_coverage',len(set(C.image_id)&set(M.image_id)),len(M)),('verified_source_hashes',int(C.source_hash_status.eq('match').sum()),len(M)),('native_decodes_ok',int(C.decode_status.eq('ok').sum()),len(M)),('native_layouts_resolved',int(C.flag_layout_resolved.sum()),len(M)),('characterization_errors',int(C.error.notna().sum()),0),('grayscale_replay_matches',int(C.gray_replay_status.eq('match').sum()),int(M.image_representation.isin(['Patch_Uint8','Standalone_Uint8']).sum())),('image_geometry_rows',len(df_image_geometry),len(M)),('observation_geometry_rows',len(P),len(O)),('observation_characterization_rows',len(df_observation_image_characteristics),len(O)),('unique_observation_characterization_ids',df_observation_image_characteristics.observation_id.nunique(),len(O)),('channel_statistic_rows',len(df_image_channel_statistics),expected_stats),('unique_channel_statistic_keys',len(df_image_channel_statistics.drop_duplicates(['image_id','channel_index','statistic_component'])),len(df_image_channel_statistics)),('channel_statistics_image_coverage',df_image_channel_statistics.image_id.nunique(),len(resolved)),('jpeg_review_rows',len(df_jpeg_characterization_review),len(review)),('jpeg_review_unique_ids',df_jpeg_characterization_review.image_id.nunique(),len(review)),('jpeg_review_diagnostic_errors',int(df_jpeg_characterization_review.error.notna().sum()),0),('observation_file_count_conservation',int(df_observation_image_characteristics.image_files.sum()),len(M))]
df_phase8_readiness=pd.DataFrame(checks,columns=['check','observed','expected']); df_phase8_readiness['flag_matches_target']=df_phase8_readiness.observed.eq(df_phase8_readiness.expected)
review_metrics={'native_band_count_review':int(C.band_count_status.eq('review').sum()),'numerical_non_float_review':int(C.numerical_dtype_status.eq('review_non_float').sum()),'native_layout_unresolved':int((~C.flag_layout_resolved).sum()),'decode_errors':int(C.error.notna().sum()),'single_pixel_files':int(C.flag_single_pixel.sum()),'single_pixel_observations':C.loc[C.flag_single_pixel.fillna(False),'observation_id'].nunique(),'non_square_files':int(C.flag_non_square.sum()),'tiny_files':int(C.flag_tiny_image.sum()),'constant_files':int(C.flag_all_channels_constant.sum()),'nonfinite_files':int(C.nonfinite_value_count.gt(0).sum()),'xml_shape_disagreements':int(G.xml_shape_status.eq('different').sum()),'patch_shape_disagreements':int(G.flag_patch_shape_match.eq(False).sum()),'jpeg_native_shape_disagreements':int((G.image_representation.eq('Standalone_Uint8')&G.flag_source_native_shape_match.eq(False)).sum()),'jpeg_review_cases':len(review),'nominal_coverage_assessable_files':int(G.flag_nominal_coverage_assessable.sum())}
# Keep total geometry counts for backward compatibility, and distinguish
# display-raster differences from native numerical/grayscale chip differences.
rgb=C.image_representation.eq('Patch_RGB')
review_metrics['patch_rgb_non_square_files']=int((rgb&C.flag_non_square.fillna(False)).sum())
review_metrics['non_rgb_non_square_files']=int((~rgb&C.flag_non_square.fillna(False)).sum())
review_metrics['patch_rgb_xml_shape_disagreements']=int((G.image_representation.eq('Patch_RGB')&G.xml_shape_status.eq('different')).sum())
review_metrics['non_rgb_xml_shape_disagreements']=int((~G.image_representation.eq('Patch_RGB')&G.xml_shape_status.eq('different')).sum())
review_metrics['patch_rgb_png_files']=int((rgb&C.image_format.eq('PNG')).sum())
for k,v in df_jpeg_characterization_review.diagnostic_status.value_counts().items(): review_metrics['jpeg_diagnostic_'+str(k)]=int(v)
df_phase8_review_metrics=pd.DataFrame(list(review_metrics.items()),columns=['metric','count'])
from opensarship.validation import reference_audit
from pathlib import PurePath
suffixes=M.filepath.map(lambda v: PurePath(v).suffix.lower())
# M and C are keyed by image ID; align rather than relying on row order.
suffix_by_id=dict(zip(M.image_id,suffixes))
csuffix=C.image_id.map(suffix_by_id)
review_metrics['png_under_tiff_extension']=int((C.image_format.eq('PNG')&csuffix.isin(['.tif','.tiff'])).sum())
review_metrics['tiff_under_png_extension']=int((C.image_format.eq('TIFF')&csuffix.eq('.png')).sum())
print('PNG content under TIFF extension:',review_metrics['png_under_tiff_extension'], '(known source anomaly; decoded by signature)')
print('TIFF content under PNG extension:',review_metrics['tiff_under_png_extension'], '(review any nonzero count; decoded by signature)')
df_phase8_review_metrics=pd.DataFrame(list(review_metrics.items()),columns=['metric','count'])
df_image_reference=reference_audit(_run_config, 'characterization', {k:int(v) for k,v in review_metrics.items() if k in ('single_pixel_files','single_pixel_observations','non_square_files','xml_shape_disagreements','jpeg_native_shape_disagreements','patch_rgb_png_files','jpeg_review_cases')}, report_metrics=True)

display(df_phase8_readiness); display(df_phase8_review_metrics)
print('Readiness checks:',int(df_phase8_readiness.flag_matches_target.sum()),'/',len(df_phase8_readiness))

# Original notebook cell 18
from opensarship.image_eligibility import image_eligibility
df_image_research_eligibility=image_eligibility(M,C)
print('Research image exclusions:', int(df_image_research_eligibility.flag_research_excluded.sum()))
PRIMARY=['df_image_research_eligibility','df_image_characteristics','df_image_channel_statistics','df_image_geometry','df_observation_sampling_geometry','df_observation_image_characteristics','df_jpeg_characterization_review']
REPORTS=['df_image_characterization_summary','df_native_layout_summary','df_radiometry_summary','df_geometry_characterization_summary','df_sampling_geometry_summary','df_jpeg_characterization_summary','df_crop_target_correlation','df_image_characterization_anomalies','df_phase8_readiness','df_phase8_review_metrics']
PHASE8_TABLES={name:globals()[name] for name in PRIMARY+REPORTS}
PHASE8_TABLES["df_image_reference"]=df_image_reference
export_rows=[]
if _run_config.export_csv:
    for name,frame in PHASE8_TABLES.items():
        folder=PHASE8_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports'); folder.mkdir(exist_ok=True)
        path=folder/f'{name}.csv'
        export_df=frame.copy()
        for col in export_df.select_dtypes(include='object').columns:
            export_df[col]=export_df[col].map(lambda v:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,tuple,dict)) else v)
        export_df.to_csv(path,index=False,encoding='utf-8-sig')
        # Read all records without requiring CSV to preserve native datatypes.
        restored_csv=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert restored_csv.shape==frame.shape and list(restored_csv.columns)==list(frame.columns),name
        export_rows.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE8_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),size_bytes=path.stat().st_size,sha256=sha256_file(path)))
        del export_df,restored_csv
checkpoint=dict(phase=8,checkpoint_version='1.0',implementation_revision='2_signature_dispatch',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,characterization_config=CONFIG,tifffile_version=tifffile.__version__,pillow_version=Image.__version__,configuration=configuration,phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE),phase3_checkpoint=str(PHASE3_CHECKPOINT_FILE),phase4_checkpoint=str(PHASE4_CHECKPOINT_FILE),phase5_checkpoint=str(PHASE5_CHECKPOINT_FILE),phase6_checkpoint=str(PHASE6_CHECKPOINT_FILE),phase7_checkpoint=str(PHASE7_CHECKPOINT_FILE),**parent_hashes,structural_ready=bool(df_phase8_readiness.flag_matches_target.all()),standalone_content_verified=False,cross_product_redundancy_verified=False,dataframes=PHASE8_TABLES)
checkpoint_path=PHASE8_OUTPUT_ROOT/'opensarship_characterization.json.gz'
write_checkpoint(checkpoint,checkpoint_path,compression='gzip')
restored=read_checkpoint(checkpoint_path,compression='gzip')
for name,frame in PHASE8_TABLES.items(): pd.testing.assert_frame_equal(frame,restored['dataframes'][name],check_dtype=True,check_exact=True)
del restored
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=checkpoint_path.name,checkpoint_sha256=sha256_file(checkpoint_path),checkpoint_size_bytes=checkpoint_path.stat().st_size,exports=export_rows,readiness=df_phase8_readiness.to_dict('records'),review_metrics=df_phase8_review_metrics.to_dict('records'),csv_files_validated=len(export_rows),checkpoint_exact_matches=len(PHASE8_TABLES))
with (PHASE8_OUTPUT_ROOT/'export_manifest.json').open('w',encoding='utf-8') as stream: json.dump(manifest,stream,indent=2,ensure_ascii=False)
print(f'Validated CSV exports: {len(export_rows)}; exact checkpoint matches: {len(PHASE8_TABLES)}')
print(f'Compressed checkpoint: {checkpoint_path.stat().st_size/1024**2:.2f} MiB')
print('Output:',PHASE8_OUTPUT_ROOT)
print('Ready for image characterization review' if checkpoint['structural_ready'] else 'Structural validation failed: review reports before advancing')
