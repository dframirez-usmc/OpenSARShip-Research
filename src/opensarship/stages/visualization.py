"""Migrated research stage: visualization.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_11_Research_Visualization_and_Publication_Artifacts_v3(2).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, gc, io, math, textwrap
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from PIL import Image
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE10_CHECKPOINT_FILE = _run_config.checkpoint(10)
PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)
CONFIG = dict(
    expected_test_observations=1212,
    verify_ancestor_hashes=True,
    seed=42,
    figure_dpi=300,
    show_figures=True,
    render_contact_sheets=True,
    render_radiometry=True,
    random_gallery_samples=20,
    render_random_gallery=False,  # optional general visual spot-check
    render_pixel_radiometry=True,  # reads usable TEST grayscale files
    bright_tail_start=128,
    render_tiff_jpeg_transfer=True,
    gallery_fontsize=18,
    gallery_title_fontsize=24,
    slide_size=(16, 9),
    class_rows_per_page=18,
    linear_length_bin_m=10.0,
    linear_width_bin_m=2.0,
    render_exceedance=False,  # optional cumulative tail companion
    transfer_residual_bin_width=8,
    transfer_min_bin_pixels=30,
    measurement_linthresh_m=10.0,
    gallery_classes_per_page=6,
    gallery_pairs_per_product=3,
    bootstrap_replicates=1000,
    preview_rows=20,
)
CONFIG.update(_stage_options)
assert CONFIG['gallery_classes_per_page']>0 and CONFIG['random_gallery_samples']>0
assert CONFIG['gallery_pairs_per_product']>0 and CONFIG['bootstrap_replicates']>=100
SPLITS=['train','test']; PRODUCTS=['GRD','SLC']
PROTOCOL='static_vessel_disjoint'
TARGETS=['ais_length_m','mt_length_overall_m','sar_manual_length_m','ais_width_m','mt_breadth_extreme_m']
TARGET_NAMES=dict(zip(TARGETS,['AIS Length','MarineTraffic Length','Manual SAR Length','AIS Width','MarineTraffic Breadth']))
BASELINES=['constant_median','native_geometry','sensor_aware_geometry']
BASELINE_NAMES=dict(zip(BASELINES,['Blind Guess (Population Median)','Chip Dimensions Only (px)','Chip + Collection Metadata']))
CLASS_FIELDS={'ais_class':'ais_ship_type_group','mt_original':'mt_elaborated_type','mt_family':'proposed_family','mt_subtype':'proposed_subtype'}
REPRESENTATIONS=['Patch','Patch_Cal','Patch_RGB','Patch_Uint8','Standalone_Uint8']

def sha256_file(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''): h.update(block)
    return h.hexdigest()
def mask(s): return s.fillna(False).astype(bool)
def numeric(s):
    a=pd.to_numeric(s,errors='coerce').to_numpy(dtype=float,na_value=np.nan)
    return pd.Series(np.where(np.isfinite(a),a,np.nan),index=s.index)
def require_key(d,key):
    key=[key] if isinstance(key,str) else list(key)
    assert not d[key].isna().any().any() and not d.duplicated(key).any(), f'Invalid key: {key}'
def select_cols(d,columns): return d[[c for c in columns if c in d.columns]].copy()

CP10_HASH=sha256_file(PHASE10_CHECKPOINT_FILE)
cp=read_checkpoint(PHASE10_CHECKPOINT_FILE,compression='gzip')
assert cp['phase']==10 and cp['checkpoint_version']=='1.0'
assert cp['implementation_revision']=='3_static_train_test_score10', 'The consolidated benchmark is required.'
assert cp['structural_ready'] and cp['split_assigned'] and cp['active_protocols']==[PROTOCOL]
configuration=cp['configuration']; EXPERIMENT_CONFIG=cp['experiment_config']
CONFIG['expected_test_observations']=EXPERIMENT_CONFIG['test_observations']
OUTPUT_ROOT=Path(configuration['output_root'])
assert PHASE10_CHECKPOINT_FILE.resolve().parent==(OUTPUT_ROOT/'benchmark').resolve()
parent_hashes={f'phase{p}_sha256':cp[f'phase{p}_sha256'] for p in range(2,10)}
parent_hashes['phase10_sha256']=CP10_HASH
LOCK_PATH=OUTPUT_ROOT/'benchmark'/'static_split_lock.json'
LOCK_HASH=sha256_file(LOCK_PATH)
assert LOCK_HASH==cp['static_split_lock_sha256'], 'Static split lock has changed.'
lock=json.loads(LOCK_PATH.read_text(encoding='utf-8'))
lock_payload={k:lock[k] for k in ['revision','parents','config','class_allowlist']}
assert hashlib.sha256(json.dumps(lock_payload,sort_keys=True).encode()).hexdigest()==lock['signature']
assert lock['revision']==cp['implementation_revision'] and lock['config']==EXPERIMENT_CONFIG
assert lock['class_allowlist']==cp['class_allowlist']
assert lock['parents']=={k:v for k,v in parent_hashes.items() if k!='phase10_sha256'}
TEST_IDS=frozenset(lock['test_observation_ids'])
assert len(TEST_IDS)==len(lock['test_observation_ids'])==CONFIG['expected_test_observations']
if CONFIG['verify_ancestor_hashes']:
    for p in range(2,10):
        path=PHASE2_CHECKPOINT_FILE if p==2 else _run_config.checkpoint(p)
        assert sha256_file(path)==parent_hashes[f'phase{p}_sha256'], f'Phase {p} lineage mismatch'
T=cp['dataframes']
ready=T['df_phase10_readiness'].flag_matches_target
assert len(ready)>0 and ready.notna().all() and ready.eq(True).all()
O=T['df_experimental_observations']; I=T['df_experimental_images']; V=T['df_experimental_dual_views']; S=T['df_experimental_splits']; P=T['df_regression_baseline_predictions']
COVERAGE=T['df_static_class_coverage']; QUALITY=T['df_static_split_quality']; METRICS=T['df_regression_baseline_metrics']; FEW=T['df_few_shot_support']; HISTORY=T['df_historical_reference_coverage']; LEAKAGE=T['df_split_leakage_audit']; TASK_SUPPORT=T['df_experimental_task_support']; ANNOTATION_REVIEW=T['df_experiment_annotation_review']
assert LEAKAGE.loc[mask(LEAKAGE.flag_required),'cross_split_groups'].eq(0).all()
for d,k in [(O,'observation_id'),(I,'image_id'),(V,'view_id'),(S,['protocol','observation_id']),(P,['protocol','target','baseline','observation_id'])]: require_key(d,k)
assert set(O.split)==set(SPLITS) and set(S.protocol)=={PROTOCOL} and len(S)==len(O)
assert set(S.observation_id)==set(O.observation_id)
assign=O.set_index('observation_id').split
assert frozenset(O.loc[O.split.eq('test'),'observation_id'])==TEST_IDS
assert set(I.observation_id)==set(O.observation_id)
for d in [I,V,S,P]:
    assert d.observation_id.isin(assign.index).all() and d.split.eq(d.observation_id.map(assign)).all()
assert P.split.eq('test').all() and P.protocol.eq(PROTOCOL).all()
for key in ['protocol_component_id','canonical_observation_id','vessel_candidate_group_id']:
    assert O[key].notna().all() and O.groupby(key).split.nunique().le(1).all(),key
assert O.loc[O.split.eq('test'),'flag_test_candidate'].eq(True).all()
image_index=I.set_index('image_id',drop=False)
for k in ['image_id_1','image_id_2']:
    assert V[k].isin(image_index.index).all()
    assert V.observation_id.eq(V[k].map(image_index.observation_id)).all()
assert I.source_image_id.isin(image_index.index).all()
assert I.observation_id.eq(I.source_image_id.map(image_index.observation_id)).all()
# Only the needed checkpoint tables stay resident. All are treated as read-only.
del cp,T; gc.collect()
assert 0 <= CONFIG['bright_tail_start'] <= 255
assert CONFIG['measurement_linthresh_m'] > 0
PHASE11_OUTPUT_ROOT=OUTPUT_ROOT/'visualization'
for d in ['dataframes','reports','figures_v3']: (PHASE11_OUTPUT_ROOT/d).mkdir(parents=True,exist_ok=True)
print(f'Frozen split verified: {len(O)-len(TEST_IDS):,} TRAIN / {len(TEST_IDS):,} TEST observations; {len(I):,} files')
print('benchmark SHA-256:',CP10_HASH,'\nStatic lock SHA-256:',LOCK_HASH)

# Original notebook cell 4
df_test=O.loc[O.split.eq('test')].copy()
df_train=O.loc[O.split.eq('train')].copy()
df_test_images=I.loc[I.split.eq('test')].copy()
df_test_dual_views=V.loc[V.split.eq('test')].copy()
df_test_splits=S.loc[S.split.eq('test')].copy()

# Prefer source grayscale TIFF, then standalone JPEG; prefer VV, then HH/VH/HV.
# This is a display choice, not an experimental selection or exclusion.
def preferred_images(images):
    g=images.loc[mask(images.flag_image_usable)&images.image_representation.isin(['Patch_Uint8','Standalone_Uint8'])].copy()
    g['_rep']=g.image_representation.map({'Patch_Uint8':0,'Standalone_Uint8':1})
    g['_pol']=g.resolved_polarization.map({'VV':0,'HH':1,'VH':2,'HV':3}).fillna(4)
    return g.sort_values(['_rep','_pol','image_id']).drop_duplicates('observation_id').drop(columns=['_rep','_pol'])
preferred=preferred_images(df_test_images)
preferred_fields=preferred[['observation_id','image_id','filepath','image_representation','resolved_polarization','image_width_px','image_height_px']].rename(columns={c:'preview_'+c for c in ['image_id','filepath','image_representation','resolved_polarization','image_width_px','image_height_px']})
INSPECTION_COLS=['observation_id','split','dataset','product_type','polarization_code','ais_ship_type_group','mt_elaborated_type','proposed_family','proposed_subtype',*TARGETS,'patch_width_px','patch_height_px','sar_incidence_angle_deg','test_metadata_quality_score','flag_test_high_quality_metadata','canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','protocol_component_id']
df_test_inspection=select_cols(df_test,INSPECTION_COLS).merge(preferred_fields,on='observation_id',how='left',validate='one_to_one')
df_test_quality_review=select_cols(df_test.loc[~mask(df_test.flag_test_high_quality_metadata)],INSPECTION_COLS+['flag_test_length_agreement','flag_test_width_agreement','flag_test_identity_accepted','flag_test_known_interference','flag_review_mt_geometry','flag_review_ais_geometry','flag_identity_conflict','eligible_ais_geometry','eligible_mt_geometry','flag_test_usable_grayscale'])
df_test_annotation_review=ANNOTATION_REVIEW.loc[ANNOTATION_REVIEW.observation_id.isin(TEST_IDS)].copy()
df_test_class_inspection=COVERAGE.sort_values(['task','test_usable_observations','label'],ascending=[True,False,True]).reset_index(drop=True)
IMAGE_INSPECTION_COLS=['image_id','observation_id','source_dataset','product_type','image_representation','resolved_polarization','image_width_px','image_height_px','native_dtype','flag_image_usable','content_status','source_image_id','filepath']

def _filter(d,**filters):
    result=d
    for column,value in filters.items():
        if value is None: continue
        if column not in result.columns: raise KeyError(column)
        values=value if isinstance(value,(list,tuple,set)) else [value]
        result=result.loc[result[column].isin(values)]
    return result

def _page(d,page=1,page_size=20,random_seed=None):
    assert page>=1 and page_size>=1
    if random_seed is not None: d=d.sample(frac=1,random_state=random_seed)
    pages=max(1,math.ceil(len(d)/page_size))
    print(f'{len(d):,} matching rows | page {page}/{pages}')
    out=d.iloc[(page-1)*page_size:page*page_size].copy()
    with pd.option_context('display.max_columns',None,'display.max_rows',page_size,'display.max_colwidth',100): display(out)
    return out

def inspect_test(dataset=None,product=None,subtype=None,family=None,ais_class=None,observation_id=None,high_quality=None,page=1,page_size=20,random_seed=None,full=False):
    """Filter TEST observations, then display a reproducible page. full=True includes all original fields."""
    d=_filter(df_test,dataset=dataset,product_type=product,proposed_subtype=subtype,proposed_family=family,ais_ship_type_group=ais_class,observation_id=observation_id,flag_test_high_quality_metadata=high_quality)
    if not full: d=df_test_inspection.loc[df_test_inspection.observation_id.isin(d.observation_id)]
    return _page(d.sort_values('observation_id'),page,page_size,random_seed)

def inspect_test_images(representation=None,polarization=None,product=None,subtype=None,observation_id=None,usable_only=False,page=1,page_size=20,random_seed=None,full=False):
    d=_filter(df_test_images,image_representation=representation,resolved_polarization=polarization,product_type=product,observation_id=observation_id)
    if subtype is not None: d=d.loc[d.observation_id.isin(_filter(df_test,proposed_subtype=subtype).observation_id)]
    if usable_only: d=d.loc[mask(d.flag_image_usable)]
    return _page((d if full else select_cols(d,IMAGE_INSPECTION_COLS)).sort_values('image_id'),page,page_size,random_seed)

def inspect_test_dual_views(representation=None,polarization_pair=None,observation_id=None,usable_only=True,page=1,page_size=20):
    d=_filter(df_test_dual_views,image_representation=representation,polarization_pair=polarization_pair,observation_id=observation_id)
    if usable_only: d=d.loc[mask(d.flag_view_usable)]
    return _page(d.sort_values('view_id'),page,page_size)

print('TEST observations:',df_test.shape,'| TRAIN observations:',df_train.shape)
print('TEST images:',df_test_images.shape,'| TEST dual-polarization views:',df_test_dual_views.shape)
print('Representative TEST observations:')
_ = inspect_test(page_size=CONFIG['preview_rows'],random_seed=CONFIG['seed'])
display(df_test_quality_review)
print('TEST physical image records:'); _ = inspect_test_images(page_size=8,random_seed=CONFIG['seed'])
print('TEST dual-polarization views:'); _ = inspect_test_dual_views(page_size=5)
display(df_test_class_inspection.loc[df_test_class_inspection.task.eq('mt_subtype')])

# Original notebook cell 7
# Colorblind-conscious palette, vector-font exports, consistent units and figure naming.
COLORS={'train':'#4C78A8','test':'#E07A28','GRD':'#0072B2','SLC':'#D55E00'}
METHOD_COLORS=dict(zip(BASELINES,['#909090','#4C78A8','#009E73']))
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':13,'axes.titlesize':16,'axes.labelsize':14,'legend.fontsize':12,'xtick.labelsize':12,'ytick.labelsize':12,'axes.spines.top':False,'axes.spines.right':False,'axes.grid':True,'grid.alpha':0.18,'axes.axisbelow':True,'pdf.fonttype':42,'ps.fonttype':42,'svg.fonttype':'none','savefig.bbox':None,'savefig.facecolor':'white','figure.facecolor':'white'})
figure_rows=[]; visual_rows=[]

# Capitalize headings while preserving technical names and acronym casing.
import re
from matplotlib.container import BarContainer
from matplotlib.ticker import FuncFormatter
LOWER_TITLE_WORDS={'a','an','and','as','at','by','for','from','in','of','on','or','the','to','versus','vs','with','not'}
def title_case(text):
    words=text.split(' ')
    return ' '.join(w if (i and w in LOWER_TITLE_WORDS) or not w or (w.startswith('(') and len(w)==3) or w in {'m','px','n','r','deg'} else re.sub(r'(^|[(-])([a-z])',lambda m:m.group(1)+m.group(2).upper(),w) for i,w in enumerate(words))

from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator, FixedLocator

def slide_subplots(*args,**kwargs):
    kwargs['figsize']=tuple(CONFIG['slide_size'])
    kwargs.setdefault('layout','constrained')
    fig,axes=plt.subplots(*args,**kwargs)
    fig.get_layout_engine().set(w_pad=.10,h_pad=.13,hspace=.12,wspace=.10)
    return fig,axes

def split_separator(fig,upper_axes,lower_axes):
    # Place rule in the whitespace between complete axes, including tick labels/titles.
    fig.canvas.draw(); renderer=fig.canvas.get_renderer()
    upper=min(ax.get_tightbbox(renderer).transformed(fig.transFigure.inverted()).y0 for ax in upper_axes)
    lower=max(ax.get_tightbbox(renderer).transformed(fig.transFigure.inverted()).y1 for ax in lower_axes)
    if upper>lower:
        y=(upper+lower)/2
        fig.add_artist(Line2D([.035,.965],[y,y],transform=fig.transFigure,color='#7C8894',lw=1.5,alpha=.8,clip_on=False))
    else:
        print('Separator omitted: no clear margin between rows.')

def linear_measurement_axis(ax,axis,limits,nbins=5):
    getattr(ax,'set_'+axis+'scale')('linear')
    getattr(ax,'set_'+axis+'lim')(limits)
    getattr(ax,axis+'axis').set_major_locator(MaxNLocator(nbins=nbins))
    getattr(ax,axis+'axis').set_major_formatter(FuncFormatter(lambda v,p:f'{v:,.0f}'))

def count_axis(ax,axis='y'):
    if axis=='y': ax.set_yscale('symlog',linthresh=1); ax.set_ylim(bottom=0); ax.yaxis.set_major_formatter(FuncFormatter(lambda v,p:f'{v:,.0f}' if v>=0 else ''))
    else: ax.set_xscale('symlog',linthresh=1); ax.set_xlim(left=0); ax.xaxis.set_major_formatter(FuncFormatter(lambda v,p:f'{v:,.0f}' if v>=0 else ''))

def label_bars(ax):
    # Labels refer to the true values, not transformed axis coordinates.
    bars=[c for c in ax.containers if isinstance(c,BarContainer)]
    for c in bars:
        vals=np.asarray(c.datavalues,dtype=float)
        percent='(%)' in (ax.get_xlabel() if c.orientation=='horizontal' else ax.get_ylabel())
        measurement='MAE (m)' in ax.get_ylabel()
        labels=[('' if not np.isfinite(v) or (getattr(ax,'_hide_zero_bar_labels',False) and v==0) else (f'{v:.2f}%' if 0 < abs(v) < 1 else f'{v:.1f}%') if percent else f'{v:.2f}' if measurement else f'{v:,.0f}') for v in vals]
        ax.bar_label(c,labels=labels,padding=3,fontsize=10)
    if bars:
        # Add headroom on value axis, in transformed space, for annotations.
        horizontal=bars[0].orientation=='horizontal'
        axis=ax.xaxis if horizontal else ax.yaxis
        lim=ax.get_xlim() if horizontal else ax.get_ylim()
        tr=axis.get_transform(); a,b=tr.transform(np.asarray(lim,dtype=float))
        if np.isfinite([a,b]).all():
            new=tr.inverted().transform([a,b+0.18*(b-a)])
            # Percentage axes cannot meaningfully exceed 100%; retain only modest label headroom.
            if '(%)' in axis.get_label_text() and lim[1]<=150: new[1]=min(new[1],150.)
            (ax.set_xlim if horizontal else ax.set_ylim)(new)

def measurement_axis(ax,axis,limits):
    getattr(ax,'set_'+axis+'scale')('symlog',linthresh=CONFIG['measurement_linthresh_m'])
    getattr(ax,'set_'+axis+'lim')(limits)
    # Limit major ticks in transformed space to avoid overlapping labels.
    threshold=CONFIG['measurement_linthresh_m']
    hi=max(abs(limits[0]),abs(limits[1])); decades=range(0,max(1,int(np.ceil(np.log10(max(hi,1))))+1))
    pos=sorted({threshold,*[m*10.**k for k in decades for m in (1,2,5) if m*10.**k>=threshold]})
    candidates=[v for v in sorted(set([0.]+pos+[-v for v in pos])) if limits[0]<=v<=limits[1]]
    tr=getattr(ax,axis+'axis').get_transform(); ends=tr.transform(np.asarray(limits,float)); span=ends[1]-ends[0]
    ticks=[]
    for v in candidates:
        if not ticks or (tr.transform([v])[0]-tr.transform([ticks[-1]])[0]) >= .14*span: ticks.append(v)
    getattr(ax,axis+'axis').set_major_locator(FixedLocator(ticks))
    getattr(ax,axis+'axis').set_major_formatter(FuncFormatter(lambda v,p:f'{v:,.0f}'))


def full_limits(values,include_zero=True):
    a=np.asarray(values,dtype=float).ravel(); a=a[np.isfinite(a)]
    if not len(a): return (0.,1.)
    lo=min(0.,a.min()) if include_zero else a.min(); hi=max(0.,a.max())
    return (float(lo*1.05 if lo<0 else lo),float(max(1.,hi*1.05)))

def symlog_bins(limits,n=40):
    # Equal-width intervals in transformed axis coordinates (not per-meter density).
    from matplotlib.scale import SymmetricalLogTransform
    tr=SymmetricalLogTransform(10,CONFIG['measurement_linthresh_m'],1)
    return tr.inverted().transform(np.linspace(*tr.transform(np.asarray(limits)),n+1))

FIGURE_NOTES={
'01':'Compare the test allocation rate across original dataset/product combinations and the number of observations versus distinct candidate vessels. Repeated observations are not independent ships.',
'02':'The long tail is retained in TRAIN; zero TEST counts identify training-only classes. Component counts indicate effective independent support, not additional images.',
'03':'Compare broad AIS and proposed family coverage. A class with few TEST observations has inherently uncertain class-specific performance.',
'04':'The test set was intentionally enriched for reliable metadata. It is a curated benchmark, not a random sample of the entire dataset.',
'05':'Each observation may have multiple polarizations and representations. The file counts do not measure independent training examples.',
'06':'Each curve gives percent of available observations per equal-symlog-width bin. The three length panels share axes; the two width panels share axes. Full ranges are retained, including outliers.',
'07':'Shared length and width axes with an empirical TRAIN-only power-law fit (log-length versus log-width). The same source-specific fit is shown in both partitions. This is descriptive, not a physical law.',
'08':'The diagonal indicates exact agreement; signed residuals are comparison minus reference versus reference measurement. Zero is perfect agreement. Length panels use shared TEST limits; width is separate. These are annotation comparisons, not independent ground-truth validation.',
'09':'Native sampling differs by SAR product; pixel spacing is not spatial resolution. These distributions are observation-weighted.',
'10':'The dashed line is a simple TRAIN-only least-squares proportional reference (meters = slope × pixels, zero intercept), not the benchmark ridge baseline. TEST scatter shows how much information remains unexplained by crop size.',
'11':'This figure summarizes per-file mean and standard deviation, not the individual pixel distribution. Low means can coexist with bright scattering centers.',
'12':'Gray is a population-biased blind guess: the median training label is predicted for every TEST vessel. Blue uses native chip dimensions in pixels (not sensor spatial resolution). Green uses those dimensions plus collection/sensor metadata. Lower MAE is better; intervals resample candidate vessels.',
'13':'The same frozen predictors are evaluated separately on GRD and SLC TEST observations. The gray population-median guess has no image or sensor input; blue uses chip dimensions and green adds collection metadata. Lower is better.',
'14':'The dashed identity line represents perfect prediction. Shared symlog axes preserve full ranges and emphasize small dimensions. These are existing held-out predictions, not newly fitted models.',
'15':'Residual = prediction minus reference; positive values are overestimation. Linear meter axes preserve absolute error magnitudes and make zero bias easy to interpret.',
'16':'Shows how many classes can supply the requested number of distinct training examples. No TEST samples are used for few-shot selection.',
'17':'Optional qualitative spot-check of a random set of distinct candidate vessels. It does not add class-coverage information beyond the curated subtype gallery.',
'18':'One usable grayscale example per represented fine-grained TEST subtype. This shows label variety, not within-class variability or model accuracy.',
'19':'Matched polarizations depict the same observation; differing scattering responses may carry complementary information.',
'20':'Matched TIFF/JPEG pairs are alternative views of the same observation. Visual agreement does not establish exact pixel equality or a known conversion function.',
'21':'Pooled actual pixel counts, with symlog intensity and logarithmic probability. Zero-count levels are omitted from the log plot; no pseudocount is added. Larger chips contribute more pixels.',
'22':'High-intensity detail: the probability at each individual intensity, not the cumulative exceedance. The 255 peak is preserved. A log probability axis reveals sparse bright returns. An optional CCDF companion sums those probabilities and therefore smooths peaks.',
'23':'Pooled equal-shape, metadata-matched pixel locations, without registration or resampling. The heatmap shows conditional intensity probabilities and the residual plot shows pooled signed differences. These diagnostics cannot establish a universal conversion function.' ,
'24':'Each bin is a fixed-width interval in meters, with percent of available observations within each population. Full observed ranges are retained; no smoothing or outlier deletion.'
}


def save_figure(fig,name,tables,description,population,separator=None):
    # Centralized presentation and interpretation, for every exported figure.
    fig.set_size_inches(*CONFIG['slide_size'],forward=True)
    if fig._suptitle is not None:
        fig._suptitle.set_text(title_case(fig._suptitle.get_text()))
        fig._suptitle.set_fontsize(CONFIG['gallery_title_fontsize'] if name.startswith(('17_','18_','19_','20_')) else 22)
    for ax in fig.axes:
        # Gallery descriptors contain case-sensitive class labels and physical units.
        if not name.startswith(('17_','18_','19_','20_')): ax.set_title(title_case(ax.get_title()))
        label_bars(ax)
    if separator is not None: split_separator(fig,*separator)
    description=description+'. '+FIGURE_NOTES.get(name[:2],'')
    # Every exported file is traceable to the analytical tables in this notebook.
    global figure_rows
    figure_rows=[r for r in figure_rows if r['figure']!=name]
    for ext in ['png','pdf','svg']:
        p=PHASE11_OUTPUT_ROOT/'figures_v3'/f'{name}.{ext}'
        fig.savefig(p,dpi=CONFIG['figure_dpi'],bbox_inches=None)
        figure_rows.append(dict(figure=name,format=ext,relative_filepath=p.relative_to(PHASE11_OUTPUT_ROOT).as_posix(),sha256=sha256_file(p),size_bytes=p.stat().st_size,population=population,source_tables=';'.join(tables),description=description))
    if CONFIG['show_figures']: plt.show()
    plt.close(fig)
    print(f'{name}: {description}')

def percent_hist(ax,values,bins,label,color,linestyle='-'):
    a=numeric(values).dropna().to_numpy()
    if len(a):
        counts,_=np.histogram(a,bins=bins)
        ax.stairs(100*counts/len(a),bins,label=f'{label} (n={len(a):,})',color=color,linestyle=linestyle,linewidth=1.6)

def shared_bins(values,n=35):
    a=numeric(values).dropna().to_numpy()
    if not len(a): return np.linspace(0,1,n+1)
    lo,hi=float(a.min()),float(a.max())
    if lo==hi: lo-=.5; hi+=.5
    return np.linspace(lo,hi,n+1)

def add_legend(ax,**kw):
    h,l=ax.get_legend_handles_labels()
    if h: ax.legend(**kw)

rows=[]
for split,g in O.groupby('split',sort=False):
    for pop,h in [('All',g),*[(f'{a} | {b}',q) for (a,b),q in g.groupby(['dataset','product_type'],observed=True)]]:
        rows.append(dict(split=split,population=pop,observations=len(h),canonical_groups=h.canonical_observation_id.nunique(),vessel_groups=h.vessel_candidate_group_id.nunique(),acquisitions=h.split_group_acquisition_id.nunique(),protocol_components=h.protocol_component_id.nunique()))
df_phase11_population=pd.DataFrame(rows)
fig,ax=slide_subplots(1,2,figsize=(11,4.3),layout='constrained')
q=df_phase11_population.loc[df_phase11_population.population.ne('All')].pivot(index='population',columns='split',values='observations').reindex(columns=SPLITS).fillna(0)
x=np.arange(len(q)); test_pct=q.test/q.sum(axis=1)*100
ax[0].bar(x,test_pct,color=COLORS['test'],width=.65); ax[0].axhline(100*len(df_test)/len(O),ls='--',color='black',lw=1,label='Overall test fraction')
ax[0].set(xticks=x,xticklabels=[s.replace(' | ','\n') for s in q.index],ylabel='Observations assigned to TEST (%)',title='(a) Dataset and product balance',ylim=(0,max(12,float(test_pct.max())*1.28)))
# Percentage bars are labeled centrally; counts are in the underlying table.
add_legend(ax[0],loc='upper center')
q=df_phase11_population.query("population=='All' and split=='test'").iloc[0]
names=['Observations','Canonical\ngroups','Candidate\nvessels','Acquisitions']; counts=[q.observations,q.canonical_groups,q.vessel_groups,q.acquisitions]
ax[1].barh(names[::-1],counts[::-1],color='#0072B2'); ax[1].set(title='(b) TEST population granularity',xlabel='Count',xlim=(0,max(counts)*1.22))
count_axis(ax[1],'x')
fig.suptitle('OpenSARShip fixed training/testing benchmark'); save_figure(fig,'01_split_population',['df_phase11_population'],'Proportional dataset allocation and candidate independence counts','TRAIN and TEST; observation/group counts')

# Full fine-grained long tail: paired observation counts and independent test components.
df_phase11_class_support=COVERAGE.copy()
q=df_phase11_class_support.loc[df_phase11_class_support.task.eq('mt_subtype')].sort_values(['test_usable_observations','train_usable_observations','label'],ascending=[False,False,True]).reset_index(drop=True)
for start in range(0,len(q),CONFIG['class_rows_per_page']):
    h=q.iloc[start:start+CONFIG['class_rows_per_page']].iloc[::-1]; y=np.arange(len(h)); fig,axes=slide_subplots(1,2,figsize=(12,max(4,0.29*len(h)+1.7)),sharey=True,layout='constrained',gridspec_kw={'width_ratios':[1.65,1]})
    axes[0].barh(y-.17,h.train_usable_observations,height=.32,color=COLORS['train'],label='TRAIN'); axes[0].barh(y+.17,h.test_usable_observations,height=.32,color=COLORS['test'],label='TEST')
    axes[0].set(yticks=y,yticklabels=h.label,xscale='symlog',xlabel='Usable observations (symlog)',title='(a) Observation support'); add_legend(axes[0],loc='lower right')
    axes[1].barh(y,h.test_usable_components,color=COLORS['test'],height=.6); axes[1].set(xscale='symlog',xlabel='Independent test components (symlog)',title='(b) Independent TEST support')
    count_axis(axes[0],'x'); count_axis(axes[1],'x')
    fig.suptitle(f'Fine-grained vessel classification: ranks {start+1}–{start+len(h)} of {len(q)}')
    save_figure(fig,f'02_subtype_support_p{start//CONFIG["class_rows_per_page"]+1:02d}',['df_phase11_class_support'],'Complete eligible subtype counts, including training-only classes','TRAIN/TEST; usable observations and components')
fig,axes=slide_subplots(1,2,figsize=(12,5.5),layout='constrained')
for ax,task in zip(axes,['ais_class','mt_family']):
    h=df_phase11_class_support.loc[df_phase11_class_support.task.eq(task)].sort_values('test_usable_observations'); y=np.arange(len(h))
    ax.barh(y-.17,h.train_usable_observations,height=.32,label='TRAIN',color=COLORS['train']); ax.barh(y+.17,h.test_usable_observations,height=.32,label='TEST',color=COLORS['test'])
    ax.set(yticks=y,yticklabels=h.label,xscale='symlog',xlabel='Usable observations (symlog)',title='AIS broad classification' if task=='ais_class' else 'Proposed vessel families'); add_legend(ax,loc='lower right')
for ax in axes: count_axis(ax,'x')
fig.suptitle('Broad and hierarchical class coverage'); save_figure(fig,'03_broad_family_support',['df_phase11_class_support'],'Full broad AIS and vessel family coverage','TRAIN/TEST usable observations')

quality_fields={'High-quality metadata':'flag_test_high_quality_metadata','Complete AIS geometry':'eligible_ais_geometry','Complete MT geometry':'eligible_mt_geometry','Fine-grained label':'eligible_mt_subtype','Accepted identity':'flag_test_identity_accepted','Usable grayscale':'flag_test_usable_grayscale','Known interference':'flag_test_known_interference'}
rows=[]
for split,g in O.groupby('split'):
    for title,col in quality_fields.items(): rows.append(dict(split=split,criterion=title,n=len(g),count=int(mask(g[col]).sum()),fraction=float(mask(g[col]).mean())))
df_phase11_quality=pd.DataFrame(rows)
df_phase11_score_distribution=O.groupby(['split','test_metadata_quality_score'],dropna=False).size().rename('observations').reset_index(); df_phase11_score_distribution['fraction']=df_phase11_score_distribution.observations/df_phase11_score_distribution.groupby('split').observations.transform('sum')
fig,axes=slide_subplots(1,2,figsize=(12,4.8),layout='constrained')
scores=np.sort(df_phase11_score_distribution.test_metadata_quality_score.dropna().unique())
for j,split in enumerate(SPLITS):
    h=df_phase11_score_distribution.loc[df_phase11_score_distribution.split.eq(split)].set_index('test_metadata_quality_score').reindex(scores)
    axes[0].bar(scores+(j-.5)*.36,100*h.fraction.fillna(0),width=.34,label=split.upper(),color=COLORS[split])
# Symlog retains zero-frequency categories; linear near zero, logarithmic above 0.01%.
axes[0]._hide_zero_bar_labels=True
axes[0].set_yscale('symlog',linthresh=.01)
axes[0].set(xticks=scores,xlabel='Metadata Quality Score (0–10)',ylabel='Within-Split Observations (%)',title='(a) Metadata Score Distribution',ylim=(0,150))
axes[0].yaxis.set_major_formatter(FuncFormatter(lambda v,p:f'{v:g}'))
axes[0].tick_params(axis='x',rotation=45); add_legend(axes[0])
h=df_phase11_quality.pivot(index='criterion',columns='split',values='fraction').reindex(list(quality_fields)); y=np.arange(len(h))
for j,split in enumerate(SPLITS): axes[1].barh(y+(j-.5)*.34,h[split]*100,height=.32,label=split.upper(),color=COLORS[split])
axes[1].set(yticks=y,yticklabels=h.index,xlim=(0,105),xlabel='Within-split observations (%)',title='(b) Annotation quality and availability'); axes[1].invert_yaxis(); add_legend(axes[1],loc='lower right')
fig.suptitle('Intentional quality enrichment of the fixed TEST benchmark'); save_figure(fig,'04_metadata_quality',['df_phase11_quality','df_phase11_score_distribution'],'Quality enrichment; optional unknown interference is not evidence of absence','TRAIN/TEST observations')

rows=[]
for (split,rep,pol),g in I.groupby(['split','image_representation','resolved_polarization'],dropna=False,observed=True):
    usable=g.loc[mask(g.flag_image_usable)]
    rows.append(dict(split=split,representation=rep,polarization=pol,files=len(g),observations=g.observation_id.nunique(),usable_files=len(usable),usable_observations=usable.observation_id.nunique()))
df_phase11_image_support=pd.DataFrame(rows)
rows=[]
for (split,rep),g in I.groupby(['split','image_representation'],observed=True):
    u=g.loc[mask(g.flag_image_usable)]; rows.append(dict(split=split,representation=rep,files=len(g),usable_files=len(u),observations=g.observation_id.nunique(),usable_observations=u.observation_id.nunique()))
df_phase11_representation_support=pd.DataFrame(rows)
fig,axes=slide_subplots(1,2,figsize=(13,5),layout='constrained')
h=df_phase11_representation_support.query("split=='test'").set_index('representation').reindex(REPRESENTATIONS).fillna(0); x=np.arange(len(h))
for ax,allcol,usecol,title in [(axes[0],'files','usable_files','(a) Physical image files'),(axes[1],'observations','usable_observations','(b) Product-specific observations')]:
    ax.bar(x-.19,h[allcol],width=.36,color='#C4CBD2',label='All'); ax.bar(x+.19,h[usecol],width=.36,color='#0072B2',label='Usable'); ax.set(xticks=x,xticklabels=h.index,title=title,ylabel='Count'); ax.tick_params(axis='x',rotation=25); count_axis(ax); add_legend(ax)
fig.suptitle('TEST representation coverage (alternative views are not independent samples)'); save_figure(fig,'05_test_representation_support',['df_phase11_representation_support','df_phase11_image_support'],'Image-file versus distinct observation coverage','TEST')

# Original notebook cell 9
GEOMETRY_COLS=['observation_id','split','dataset','product_type','canonical_observation_id','vessel_candidate_group_id','ais_ship_type_group','proposed_family','proposed_subtype',*TARGETS,'patch_width_px','patch_height_px','patch_area_px','range_pixel_spacing_m','azimuth_pixel_spacing_m','sar_incidence_angle_deg','conditional_ground_range_spacing_m','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m']
df_phase11_geometry=select_cols(O,GEOMETRY_COLS)
for c in TARGETS+['patch_width_px','patch_height_px','patch_area_px','range_pixel_spacing_m','azimuth_pixel_spacing_m','sar_incidence_angle_deg','conditional_ground_range_spacing_m','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m']:
    if c in df_phase11_geometry: df_phase11_geometry[c]=numeric(df_phase11_geometry[c])
rows=[]
for (split,product),g in df_phase11_geometry.groupby(['split','product_type']):
    for target in TARGETS:
        a=g[target].dropna(); rows.append(dict(split=split,product_type=product,target=target,observations=len(g),available=len(a),missing=len(g)-len(a),minimum_m=a.min(),median_m=a.median(),mean_m=a.mean(),p95_m=a.quantile(.95),maximum_m=a.max()))
df_phase11_target_summary=pd.DataFrame(rows)
LENGTH_LIMITS=full_limits(df_phase11_geometry[TARGETS[:3]])
WIDTH_LIMITS=full_limits(df_phase11_geometry[TARGETS[3:]])
fig,axes=slide_subplots(2,3,figsize=(13,7),layout='constrained'); axes.flat[-1].axis('off')
for ax,target in zip(axes.flat,TARGETS):
    limits=LENGTH_LIMITS if target in TARGETS[:3] else WIDTH_LIMITS
    bins=symlog_bins(limits,40)
    measurement_axis(ax,'x',limits)
    for split in SPLITS:
        percent_hist(ax,df_phase11_geometry.loc[df_phase11_geometry.split.eq(split),target],bins,split.upper(),COLORS[split])
    ax.set(title=TARGET_NAMES[target],xlabel='Measurement (m; Symlog)',ylabel='Observations per Bin (%)'); add_legend(ax)
for group in [axes[0],axes[1,:2]]:
    ymax=max(ax.get_ylim()[1] for ax in group)
    for ax in group: ax.set_ylim(0,ymax)
fig.suptitle('Physical dimension distributions — TRAIN versus TEST (full observed ranges)'); save_figure(fig,'06_physical_dimension_distributions',['df_phase11_geometry','df_phase11_target_summary'],'Three length panels, followed by two width/breadth panels; no outlier clipping','TRAIN/TEST observations with available target',separator=(axes[0],axes[1,:2]))
# Standalone full-width target distributions, with equal physical bin widths.
# These are percentages within each source population, not a density per unit meter.
rows=[]
for idx,target in enumerate(TARGETS,1):
    a=df_phase11_geometry[target].dropna(); step=CONFIG['linear_length_bin_m'] if idx<=3 else CONFIG['linear_width_bin_m']
    assert step>0
    lo=min(0.,float(a.min())) if len(a) else 0.; lo=math.floor(lo/step)*step
    hi=max(lo+step,math.ceil(float(a.max())/step)*step) if len(a) else lo+step
    bins=np.arange(lo,hi+step*.5,step)
    fig,ax=slide_subplots(1,1)
    for pop,values,color,style in [('All',a,'#333333','--'),*[(split.upper(),df_phase11_geometry.loc[df_phase11_geometry.split.eq(split),target],COLORS[split],'-') for split in SPLITS]]:
        q=numeric(values).dropna().to_numpy(); counts,_=np.histogram(q,bins=bins)
        assert counts.sum()==len(q)
        if len(q): ax.stairs(100*counts/len(q),bins,label=f'{pop} (n={len(q):,})',color=color,linestyle=style,linewidth=2.2)
        for low,high,count in zip(bins[:-1],bins[1:],counts): rows.append(dict(target=target,population=pop,bin_lower_m=low,bin_upper_m=high,observations=int(count),available=len(q),percentage=100*count/len(q) if len(q) else np.nan))
    ax.set(xlabel=TARGET_NAMES[target]+' (m)',ylabel=f'Observations per {step:g} m Bin (%)',xlim=(lo,hi),ylim=(0,None)); ax.xaxis.set_major_locator(MaxNLocator(nbins=10)); add_legend(ax)
    fig.suptitle(f'{TARGET_NAMES[target]} Distribution — TRAIN, TEST and Combined')
    save_figure(fig,f'24_{idx:02d}_{target}_distribution',['df_phase11_target_histograms'],'Equal-width physical bins; all available finite annotations','TRAIN, TEST and combined observations')
df_phase11_target_histograms=pd.DataFrame(rows,columns=['target','population','bin_lower_m','bin_upper_m','observations','available','percentage'])

# Empirical length-width cluster trend: train-only log-log regression, not a forced proportional line.
rows=[]
fig,axes=slide_subplots(2,2,sharex=True,sharey=True)
for row,(xcol,ycol,title) in enumerate([('ais_length_m','ais_width_m','AIS'),('mt_length_overall_m','mt_breadth_extreme_m','MarineTraffic')]):
    tr=df_phase11_geometry.loc[df_phase11_geometry.split.eq('train'),[xcol,ycol]].dropna()
    tr=tr.loc[tr[xcol].gt(0)&tr[ycol].gt(0)]
    slope=intercept=np.nan
    if len(tr)>=2 and tr[xcol].nunique()>1: slope,intercept=np.polyfit(np.log(tr[xcol]),np.log(tr[ycol]),1)
    rows.append(dict(source=title,length_field=xcol,width_field=ycol,training_n=len(tr),log_intercept=intercept,exponent=slope,coefficient=np.exp(intercept),minimum_train_length_m=tr[xcol].min(),maximum_train_length_m=tr[xcol].max()))
    for col,split in enumerate(SPLITS):
        ax=axes[row,col]; h=df_phase11_geometry.loc[df_phase11_geometry.split.eq(split),[xcol,ycol,'product_type']].dropna()
        for product,g in h.groupby('product_type'): ax.scatter(g[xcol],g[ycol],s=9 if split=='train' else 15,alpha=.22 if split=='train' else .55,color=COLORS.get(product,'#888888'),label=f'{product} (n={len(g):,})',rasterized=True,edgecolors='none')
        if np.isfinite(slope):
            xx=np.geomspace(tr[xcol].min(),tr[xcol].max(),200); yy=np.exp(intercept)*xx**slope
            ax.plot(xx,yy,'k--',lw=2,label=f'TRAIN fit: W = {np.exp(intercept):.2f} L^{slope:.2f}')
        ax.set(title=f'{title} | {split.upper()}',xlabel='Length (m)',ylabel='Width / Breadth (m)'); measurement_axis(ax,'x',LENGTH_LIMITS); measurement_axis(ax,'y',WIDTH_LIMITS); add_legend(ax,fontsize=11)
df_phase11_joint_geometry_fit=pd.DataFrame(rows)
fig.suptitle('Joint Vessel Length and Width Distributions — Empirical Cluster Trend'); save_figure(fig,'07_joint_geometry',['df_phase11_geometry','df_phase11_joint_geometry_fit'],'Positive TRAIN dimensions determine a power-law trend; same trend overlaid on TEST, with no TEST fitting','TRAIN/TEST paired observations')


PAIRS=[('ais_length_m','mt_length_overall_m','AIS vs MarineTraffic length'),('ais_length_m','sar_manual_length_m','AIS vs manual SAR length'),('mt_length_overall_m','sar_manual_length_m','MarineTraffic vs manual SAR length'),('ais_width_m','mt_breadth_extreme_m','AIS vs MarineTraffic width')]
parts=[]; rows=[]
for a,b,label in PAIRS:
    q=df_phase11_geometry[['observation_id','split','product_type','vessel_candidate_group_id',a,b]].dropna().rename(columns={a:'reference_m',b:'comparison_m'})
    q=q.assign(pair=label,reference_field=a,comparison_field=b,mean_m=(q.reference_m+q.comparison_m)/2,difference_m=q.comparison_m-q.reference_m); parts.append(q)
    for split,g in q.groupby('split'):
        for product,h in [('All',g),*list(g.groupby('product_type'))]:
            err=h.difference_m; sd=err.std(ddof=1)
            rows.append(dict(pair=label,split=split,product_type=product,n=len(h),vessel_groups=h.vessel_candidate_group_id.nunique(),mean_bias_m=err.mean(),mae_m=err.abs().mean(),rmse_m=np.sqrt((err**2).mean()),sd_m=sd,lower_agreement_m=err.mean()-1.96*sd,upper_agreement_m=err.mean()+1.96*sd,pearson=h.reference_m.corr(h.comparison_m) if len(h)>1 and h.reference_m.nunique()>1 and h.comparison_m.nunique()>1 else np.nan))
df_phase11_annotation_pairs=pd.concat(parts,ignore_index=True); df_phase11_annotation_summary=pd.DataFrame(rows)
# TEST-only limits, linear axes, no clipping of any plotted observation.
# Use three separate slide pages to keep measurement and residual panels legible.
for group_name,pairs,fig_name in [('Length — 1 of 2',PAIRS[:2],'08_annotation_agreement'),('Length — 2 of 2',PAIRS[2:3],'08_annotation_agreement_length_p02'),('Width / Breadth',PAIRS[3:],'08_annotation_agreement_width')]:
    same_kind=PAIRS[:3] if pairs[0][0]!='ais_width_m' else PAIRS[3:]
    all_pairs=df_phase11_annotation_pairs.loc[df_phase11_annotation_pairs.split.eq('test')&df_phase11_annotation_pairs.pair.isin([p[2] for p in same_kind])]
    limits=full_limits(all_pairs[['reference_m','comparison_m']])
    # Residual scale is pair-specific so sub-meter AIS/MT agreement remains visible.
    fig,axes=slide_subplots(len(pairs),2,squeeze=False)
    for row,(a,b,label) in enumerate(pairs):
        h=df_phase11_annotation_pairs.query("split=='test' and pair==@label"); ax,bx=axes[row]
        for prod,g in h.groupby('product_type'):
            color=COLORS.get(prod,'#888888'); ax.scatter(g.reference_m,g.comparison_m,s=17,alpha=.5,color=color,label=prod,rasterized=True,edgecolors='none'); bx.scatter(g.reference_m,g.difference_m,s=17,alpha=.5,color=color,label=prod,rasterized=True,edgecolors='none')
        ax.plot(limits,limits,'k--',lw=1.4,label='Exact Agreement'); linear_measurement_axis(ax,'x',limits); linear_measurement_axis(ax,'y',limits); ax.set_aspect('equal',adjustable='box')
        bx.axhline(0,color='black',ls='--',lw=1.4,label='Zero Difference'); linear_measurement_axis(bx,'x',limits)
        if len(h):
            bias=h.difference_m.mean(); mae=h.difference_m.abs().mean()
            bx.axhline(bias,color='#777777',lw=1.2,label=f'Mean Bias: {bias:.2f} m')
            extent=max(float(h.difference_m.abs().max())*1.08,.1); bx.set_ylim(-extent,extent)
            bx.text(.97,.96,f'MAE = {mae:.2f} m',transform=bx.transAxes,ha='right',va='top',fontsize=12,bbox=dict(facecolor='white',edgecolor='none',alpha=.8))
        ax.set(title=f'{label} (n={len(h):,})',xlabel=TARGET_NAMES[a]+' (m)',ylabel=TARGET_NAMES[b]+' (m)'); bx.set(title='Signed Annotation Residuals',xlabel=TARGET_NAMES[a]+' (m)',ylabel='Comparison − Reference (m)'); add_legend(ax,fontsize=10); add_legend(bx,fontsize=10,loc='lower left')
    fig.suptitle(f'TEST Annotation Agreement — {group_name}')
    save_figure(fig,fig_name,['df_phase11_annotation_pairs','df_phase11_annotation_summary'],'Reference-versus-comparison and signed residuals on linear axes; not independent ground-truth validation','TEST paired observations')
# 95% descriptive Bland–Altman limits are retained in the CSV, no longer used as the main figure.


# Original notebook cell 11
# Sensor metadata are observation-weighted here, not unique acquisition-weighted.
SENSOR_FIELDS={'range_pixel_spacing_m':'Native range spacing (m)','azimuth_pixel_spacing_m':'Native azimuth spacing (m)','sar_incidence_angle_deg':'Incidence angle (deg)','patch_width_px':'Native Patch width (px)'}
rows=[]
for (split,product),g in df_phase11_geometry.groupby(['split','product_type']):
    for col,label in SENSOR_FIELDS.items():
        a=g[col].dropna(); rows.append(dict(split=split,product_type=product,attribute=col,n=len(a),median=a.median(),p05=a.quantile(.05),p95=a.quantile(.95),minimum=a.min(),maximum=a.max()))
df_phase11_sensor_summary=pd.DataFrame(rows)
fig,axes=slide_subplots(2,2,figsize=(11,7),layout='constrained')
for ax,(col,label) in zip(axes.flat,SENSOR_FIELDS.items()):
    bins=shared_bins(df_phase11_geometry[col],35)
    for product in PRODUCTS:
        percent_hist(ax,df_phase11_geometry.loc[df_phase11_geometry.product_type.eq(product)&df_phase11_geometry.split.eq('test'),col],bins,product,COLORS[product])
    ax.set(xlabel=label,ylabel='Available TEST observations per bin (%)'); add_legend(ax)
fig.suptitle('Native SAR sampling and chip geometry — fixed TEST observations'); save_figure(fig,'09_test_sensor_geometry',['df_phase11_geometry','df_phase11_sensor_summary'],'Observation-weighted distributions; native spacing is not resolution','TEST')
rows=[]
for (split,product),g in df_phase11_geometry.groupby(['split','product_type']):
    for target in ['ais_length_m','ais_width_m']:
        for col in ['patch_width_px','patch_height_px','patch_area_px','conditional_chip_ground_width_m','conditional_chip_azimuth_height_m']:
            h=g[[col,target]].dropna(); ok=len(h)>1 and h[col].nunique()>1 and h[target].nunique()>1
            rows.append(dict(split=split,product_type=product,predictor=col,target=target,n=len(h),pearson=h[col].corr(h[target]) if ok else np.nan,spearman=h[col].rank().corr(h[target].rank()) if ok else np.nan))
df_phase11_crop_summary=pd.DataFrame(rows)
crop_line_rows=[]
fig,axes=slide_subplots(2,2,figsize=(11,7),layout='constrained',sharex=True,sharey='row')
for row,target in enumerate(['ais_length_m','ais_width_m']):
    for col,product in enumerate(PRODUCTS):
        ax=axes[row,col]; h=df_phase11_geometry.loc[df_phase11_geometry.split.eq('test')&df_phase11_geometry.product_type.eq(product),['patch_width_px',target]].dropna()
        ax.scatter(h.patch_width_px,h[target],s=12,alpha=.5,color=COLORS[product],edgecolors='none',rasterized=True)
        # Reference slope learned from TRAIN only; no test-set fitting.
        tr=df_phase11_geometry.loc[df_phase11_geometry.split.eq('train')&df_phase11_geometry.product_type.eq(product),['patch_width_px',target]].dropna()
        tr=tr.loc[tr.patch_width_px.gt(0)&tr[target].gt(0)]
        x=tr.patch_width_px.to_numpy(float); y=tr[target].to_numpy(float)
        slope=float(x@y/(x@x)) if len(x) and x@x>0 else np.nan
        crop_line_rows.append(dict(product_type=product,target=target,training_n=len(x),slope_m_per_px=slope))
        if np.isfinite(slope) and len(h):
            xx=np.array([0.,float(h.patch_width_px.max())]); ax.plot(xx,slope*xx,'k--',lw=1.5,label=f'TRAIN proportional: {slope:.3f} m/px'); add_legend(ax)
        stat=df_phase11_crop_summary.loc[df_phase11_crop_summary.split.eq('test')&df_phase11_crop_summary.product_type.eq(product)&df_phase11_crop_summary.predictor.eq('patch_width_px')&df_phase11_crop_summary.target.eq(target)]
        rho=stat.pearson.iloc[0] if len(stat) else np.nan
        ax.set(title=f'{product} | r={rho:.3f} | n={len(h):,}',xlabel='Native Patch width (px)',ylabel=TARGET_NAMES[target]+' (m)')
df_phase11_crop_reference=pd.DataFrame(crop_line_rows)
fig.suptitle('Crop-size predictive information: geometric prior, not an exclusion criterion'); save_figure(fig,'10_crop_predictive_information',['df_phase11_geometry','df_phase11_crop_summary','df_phase11_crop_reference'],'Descriptive correlations and TRAIN-only proportional reference; no experimental exclusion','TEST',separator=(axes[0],axes[1]))

# image characterization native grayscale statistics; no bulk image re-decoding.
rad_cols=['image_id','native_gray_mean','native_gray_std','native_gray_unique','mean_channel_p99_minus_p01']
rad_base_cols=['image_id','observation_id','split','product_type','image_representation','resolved_polarization','flag_image_usable']
df_phase11_grayscale=pd.DataFrame(columns=rad_base_cols+rad_cols[1:]); radiometry_status='not_requested'
if CONFIG['render_radiometry']:
    p8=OUTPUT_ROOT/'characterization'/'opensarship_characterization.json.gz'
    assert sha256_file(p8)==parent_hashes['phase8_sha256']
    cp8=read_checkpoint(p8,compression='gzip'); assert cp8['phase']==8 and cp8.get('implementation_revision')=='2_signature_dispatch' and cp8['structural_ready']
    char=cp8['dataframes']['df_image_characteristics']; require_key(char,'image_id')
    assert set(char.image_id)==set(I.image_id)
    missing=set(rad_cols)-set(char.columns)
    if missing: raise KeyError(f'image characterization grayscale statistic columns missing: {sorted(missing)}')
    q=I.loc[I.image_representation.isin(['Patch_Uint8','Standalone_Uint8']),rad_base_cols]
    df_phase11_grayscale=q.merge(char[rad_cols],on='image_id',validate='one_to_one'); assert len(q)==len(df_phase11_grayscale)
    del cp8,char; gc.collect()
    radiometry_status='rendered'
    fig,axes=slide_subplots(2,2,figsize=(11,7),layout='constrained')
    for row,product in enumerate(PRODUCTS):
        h=df_phase11_grayscale.loc[df_phase11_grayscale.split.eq('test')&df_phase11_grayscale.product_type.eq(product)]
        for col,field in enumerate(['native_gray_mean','native_gray_std']):
            ax=axes[row,col]
            for rep,color in [('Patch_Uint8','#0072B2'),('Standalone_Uint8','#D55E00')]:
                percent_hist(ax,h.loc[h.image_representation.eq(rep),field],np.r_[0,np.geomspace(1,255 if col==0 else 128,39)],rep,color)
            ax.set(title=product,xlabel='Per-File Grayscale '+('Mean' if col==0 else 'Standard Deviation')+' (Intensity Units)',ylabel='Files per bin (%)',xscale='symlog'); add_legend(ax)
    fig.suptitle('Per-File Grayscale Statistics by Product and Representation'); save_figure(fig,'11_test_grayscale_radiometry',['df_phase11_grayscale'],'File-weighted grayscale statistics; TIFF and JPEG are alternative views','TEST image files')

# True pixel radiometry: count every grayscale pixel in each usable TEST file.
# This is a pooled pixel distribution, not an equal-image or equal-vessel average.
def read_verified_gray(row):
    assert row.split=='test' and row.observation_id in TEST_IDS
    raw=Path(row.filepath).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=row.file_sha256: raise ValueError('SHA-256 mismatch')
    with Image.open(io.BytesIO(raw)) as im:
        im.load()
        if im.size!=(int(row.image_width_px),int(row.image_height_px)): raise ValueError('Native image shape changed')
        return np.asarray(im.convert('L'),dtype=np.uint8).copy()

pixel_rows=[]; pixel_audit=[]
if CONFIG['render_pixel_radiometry']:
    images=df_test_images.loc[mask(df_test_images.flag_image_usable)&df_test_images.image_representation.isin(['Patch_Uint8','Standalone_Uint8'])]
    for (prod,rep),g in images.groupby(['product_type','image_representation'],observed=True):
        counts=np.zeros(256,dtype=np.int64); successful=0
        for r in g.itertuples(index=False):
            rec=dict(image_id=r.image_id,observation_id=r.observation_id,product_type=prod,representation=rep,status='failed',pixels=0,error=None)
            try:
                a=read_verified_gray(r); counts+=np.bincount(a.ravel(),minlength=256); successful+=1
                rec.update(status='ok',pixels=a.size)
            except Exception as e: rec['error']=f'{type(e).__name__}: {e}'
            pixel_audit.append(rec)
        total=int(counts.sum()); tail=np.cumsum(counts[::-1])[::-1]
        for level in range(256):
            pixel_rows.append(dict(product_type=prod,representation=rep,intensity=level,pixels=int(counts[level]),total_pixels=total,files=successful,probability=counts[level]/total if total else np.nan,exceedance=tail[level]/total if total else np.nan))
df_phase11_pixel_histogram=pd.DataFrame(pixel_rows,columns=['product_type','representation','intensity','pixels','total_pixels','files','probability','exceedance'])
df_phase11_pixel_audit=pd.DataFrame(pixel_audit,columns=['image_id','observation_id','product_type','representation','status','pixels','error'])
if len(df_phase11_pixel_histogram):
    modes=['full','bright']+(['exceedance'] if CONFIG['render_exceedance'] else [])
    for mode in modes:
        fig,axes=slide_subplots(1,2,sharex=True,sharey=True)
        for ax,prod in zip(axes,PRODUCTS):
            for rep,color in [('Patch_Uint8','#0072B2'),('Standalone_Uint8','#D55E00')]:
                q=df_phase11_pixel_histogram.query('product_type==@prod and representation==@rep')
                field='exceedance' if mode=='exceedance' else 'probability'
                if mode!='full': q=q.loc[q.intensity.ge(CONFIG['bright_tail_start'])]
                ax.plot(q.intensity,q[field].where(q[field].gt(0)),color=color,label=rep,linewidth=2)
                if mode=='bright' and len(q) and q.loc[q.intensity.eq(255),field].gt(0).any():
                    end=q.loc[q.intensity.eq(255)].iloc[0]; ax.scatter([255],[end[field]],color=color,s=35,zorder=4)
            ax.set(title=prod,yscale='log',xlabel='Grayscale Pixel Intensity (0–255)',ylabel='Fraction at or Above Threshold' if mode=='exceedance' else 'Fraction of All Pixels at Intensity')
            if mode!='full': ax.set_xlim(CONFIG['bright_tail_start'],255)
            else: ax.set_xscale('symlog',linthresh=8); ax.set_xlim(0,255)
            add_legend(ax)
        name,title={'full':('21_pixel_intensity_distribution','Pooled Grayscale Pixel Intensity Distribution — TEST'),'bright':('22_bright_pixel_tail','Bright Pixel Intensity Distribution — TEST'),'exceedance':('22b_bright_pixel_exceedance','Bright Pixel Intensity Exceedance — TEST')}[mode]
        fig.suptitle(title); save_figure(fig,name,['df_phase11_pixel_histogram','df_phase11_pixel_audit'],'All usable TEST grayscale pixels; native intensity scale; no smoothing','TEST usable grayscale files')
print('Pixel radiometry: files read',len(df_phase11_pixel_audit),'| failures',int(df_phase11_pixel_audit.status.eq('failed').sum()))


# Original notebook cell 13
# Read-only analysis of predictions frozen in benchmark. No fit, tuning, or test-set model selection.
df_phase11_baseline_predictions=P.copy(); df_phase11_baseline_predictions['residual_m']=numeric(P.predicted_m)-numeric(P.actual_m); df_phase11_baseline_predictions['absolute_error_m']=df_phase11_baseline_predictions.residual_m.abs()
assert df_phase11_baseline_predictions[['actual_m','predicted_m','residual_m']].apply(numeric).notna().all().all()
assert set(P.target)<=set(TARGETS) and set(P.baseline)<=set(BASELINES)
# All three baseline methods must use identical test observations for each target.
assert P.groupby(['target','observation_id']).baseline.nunique().eq(len(BASELINES)).all()
assert P.groupby(['target','observation_id']).actual_m.nunique().eq(1).all()

rows=[]
for (target,baseline),g in df_phase11_baseline_predictions.groupby(['target','baseline']):
    for population,h in [('All',g),*list(g.groupby('product_type'))]:
        e=h.residual_m; den=((h.actual_m-h.actual_m.mean())**2).sum()
        rows.append(dict(target=target,baseline=baseline,population=population,n=len(h),vessel_groups=h.vessel_candidate_group_id.nunique(),mae_m=e.abs().mean(),rmse_m=np.sqrt((e**2).mean()),mean_bias_m=e.mean(),r2=1-(e**2).sum()/den if den>0 else np.nan))
df_phase11_baseline_metrics=pd.DataFrame(rows)
prior=METRICS.loc[METRICS.split.eq('test')&METRICS.population.isin(['All','GRD','SLC']),['target','baseline','population','n','mae_m','rmse_m']]
audit=df_phase11_baseline_metrics.merge(prior,on=['target','baseline','population'],suffixes=('_recomputed','_phase10'),validate='one_to_one',how='outer',indicator=True)
assert audit._merge.eq('both').all() and audit.n_recomputed.eq(audit.n_phase10).all()
for col in ['mae_m','rmse_m']: assert np.allclose(audit[col+'_recomputed'],audit[col+'_phase10'],rtol=1e-10,atol=1e-9)

# Cluster bootstrap over candidate vessels, with observation-weighted MAE in each replicate.
# Use identical sampled clusters for all methods for a given target/population.
# Descriptive conditional uncertainty, not evidence of independence across acquisitions.
rows=[]; rng=np.random.default_rng(CONFIG['seed'])
for target,g in df_phase11_baseline_predictions.groupby('target',sort=True):
    for pop,h in [('All',g),*list(g.groupby('product_type',sort=True))]:
        ag=h.groupby(['vessel_candidate_group_id','baseline']).absolute_error_m.agg(['sum','count'])
        sums=ag['sum'].unstack('baseline').reindex(columns=BASELINES); counts=ag['count'].unstack('baseline').reindex(columns=BASELINES)
        assert sums.notna().all().all() and counts.notna().all().all() and counts.nunique(axis=1).eq(1).all()
        a=sums.to_numpy(float); n=counts.iloc[:,0].to_numpy(float); k=len(n)
        ci=np.full((2,len(BASELINES)),np.nan)
        if k>=2:
            results=[]
            for start in range(0,CONFIG['bootstrap_replicates'],100):
                draw=rng.integers(0,k,size=(min(100,CONFIG['bootstrap_replicates']-start),k)); results.append(a[draw].sum(axis=1)/n[draw].sum(axis=1)[:,None])
            ci=np.quantile(np.concatenate(results,axis=0),[.025,.975],axis=0)
        for j,baseline in enumerate(BASELINES): rows.append(dict(target=target,population=pop,baseline=baseline,observations=int(n.sum()),vessel_groups=k,mae_m=a[:,j].sum()/n.sum(),ci95_lower_m=ci[0,j],ci95_upper_m=ci[1,j],bootstrap_replicates=CONFIG['bootstrap_replicates'] if k>=2 else 0))
df_phase11_baseline_ci=pd.DataFrame(rows)
fig,axes=slide_subplots(1,2,figsize=(14,5.5),layout='constrained',gridspec_kw={'width_ratios':[1.4,1]})
for ax,targets in zip(axes,[TARGETS[:3],TARGETS[3:]]):
    x=np.arange(len(targets))
    for j,method in enumerate(BASELINES):
        h=df_phase11_baseline_ci.query("population=='All' and baseline==@method").set_index('target').reindex(targets); vals=h.mae_m.to_numpy(float); lo=h.ci95_lower_m.to_numpy(float); hi=h.ci95_upper_m.to_numpy(float)
        err=np.vstack([np.maximum(0,vals-lo),np.maximum(0,hi-vals)]); err=np.where(np.isfinite(err),err,0)
        ax.bar(x+(j-1)*.25,vals,.24,label=BASELINE_NAMES[method],color=METHOD_COLORS[method],yerr=err,capsize=3,error_kw={'lw':.9})
    ax.set(xticks=x,xticklabels=[TARGET_NAMES[t].replace(' ','\n',1) for t in targets],ylabel='MAE (m) — Lower Is Better',title='Length estimation' if targets[0]==TARGETS[0] else 'Width estimation'); add_legend(ax)
fig.suptitle('Frozen Geometric Baselines — TEST Set (Lower Is Better)'); save_figure(fig,'12_baseline_mae',['df_phase11_baseline_metrics','df_phase11_baseline_ci'],'Identical complete-case TEST population for all methods within each target','TEST')
fig,axes=slide_subplots(1,2,figsize=(13,5),layout='constrained')
for ax,target in zip(axes,['ais_length_m','ais_width_m']):
    x=np.arange(2)
    for j,method in enumerate(BASELINES):
        h=df_phase11_baseline_metrics.loc[df_phase11_baseline_metrics.target.eq(target)&df_phase11_baseline_metrics.baseline.eq(method)].set_index('population').reindex(PRODUCTS)
        ax.bar(x+(j-1)*.25,h.mae_m,.24,color=METHOD_COLORS[method],label=BASELINE_NAMES[method])
    ax.set(xticks=x,xticklabels=PRODUCTS,ylabel='MAE (m) — Lower Is Better',title=TARGET_NAMES[target]); add_legend(ax)
fig.suptitle('Frozen Geometric Baselines by SAR Product — TEST Set (Lower Is Better)'); save_figure(fig,'13_baseline_product_mae',['df_phase11_baseline_metrics'],'Existing benchmark predictions, stratified by product','TEST')
pred_limits={}
for key,targets in [('length',TARGETS[:3]),('width',TARGETS[3:])]:
    q=df_phase11_baseline_predictions.loc[df_phase11_baseline_predictions.target.isin(targets)&df_phase11_baseline_predictions.baseline.eq('sensor_aware_geometry')]
    pred_limits[key]=full_limits(q[['actual_m','predicted_m']])
fig,axes=slide_subplots(2,3,figsize=(12,8),layout='constrained'); axes.flat[-1].axis('off')
for ax,target in zip(axes.flat,TARGETS):
    h=df_phase11_baseline_predictions.loc[df_phase11_baseline_predictions.target.eq(target)&df_phase11_baseline_predictions.baseline.eq('sensor_aware_geometry')]
    for prod,g in h.groupby('product_type'): ax.scatter(g.actual_m,g.predicted_m,s=10,alpha=.45,color=COLORS.get(prod,'#888888'),label=prod,edgecolors='none',rasterized=True)
    if len(h):
        limits=pred_limits['length' if target in TARGETS[:3] else 'width']; ax.plot(limits,limits,'k--',lw=1); measurement_axis(ax,'x',limits); measurement_axis(ax,'y',limits); ax.set_aspect('equal',adjustable='box')
    ax.set(title=f'{TARGET_NAMES[target]} (n={len(h):,})',xlabel='Reference (m)',ylabel='Predicted (m)'); add_legend(ax)
fig.suptitle('Sensor-Aware Geometric Baseline: Predicted Versus Reference — TEST'); save_figure(fig,'14_baseline_prediction_scatter',['df_phase11_baseline_predictions'],'Predictions from the benchmark sensor-aware ridge baseline','TEST',separator=(axes[0],axes[1,:2]))
fig,axes=slide_subplots(2,3,figsize=(13,7),layout='constrained'); axes.flat[-1].axis('off')
for ax,target in zip(axes.flat,TARGETS):
    h=df_phase11_baseline_predictions.loc[df_phase11_baseline_predictions.target.eq(target)&df_phase11_baseline_predictions.baseline.eq('sensor_aware_geometry')]
    for prod,g in h.groupby('product_type'): ax.scatter(g.actual_m,g.residual_m,s=11,alpha=.45,color=COLORS.get(prod,'#888888'),label=prod,edgecolors='none',rasterized=True)
    ax.axhline(0,color='black',ls='--',lw=1); ax.set(title=TARGET_NAMES[target],xlabel='Reference (m)',ylabel='Prediction − reference (m)'); add_legend(ax)
for group in [axes[0],axes[1,:2]]:
    xlim=(min(ax.get_xlim()[0] for ax in group),max(ax.get_xlim()[1] for ax in group))
    ymax=max(abs(v) for ax in group for v in ax.get_ylim())
    for ax in group: ax.set(xlim=xlim,ylim=(-ymax,ymax))
fig.suptitle('Sensor-Aware Geometric Baseline: Signed Residuals — TEST'); save_figure(fig,'15_baseline_residuals',['df_phase11_baseline_predictions'],'Full held-out residual distributions; no axis clipping or refit','TEST',separator=(axes[0],axes[1,:2]))

# Original notebook cell 15
df_phase11_few_shot_support=FEW.copy(); df_phase11_historical_reference=HISTORY.copy()
rows=[]
for (task,k,seed),g in FEW.groupby(['task','requested_k','seed'],observed=True):
    rows.append(dict(task=task,requested_k=k,seed=seed,classes=len(g),complete_classes=int(mask(g.flag_complete).sum()),fraction_complete=float(mask(g.flag_complete).mean()),selected_samples=int(g.available_selected.sum())))
df_phase11_few_shot_summary=pd.DataFrame(rows,columns=['task','requested_k','seed','classes','complete_classes','fraction_complete','selected_samples'])
if len(df_phase11_few_shot_summary):
    tasks=df_phase11_few_shot_summary.task.unique()
    for j,task in enumerate(tasks):
        fig,ax=slide_subplots(1,1)
        h=df_phase11_few_shot_summary.loc[df_phase11_few_shot_summary.task.eq(task)]
        for seed,g in h.groupby('seed'): g=g.sort_values('requested_k'); ax.plot(g.requested_k,100*g.fraction_complete,'o-',label=f'Seed {seed}')
        ax.set(xticks=sorted(h.requested_k.unique()),xlabel='Requested Training Shots per Class',ylabel='Classes with Complete Episode (%)',ylim=(0,105),title=str(task)); add_legend(ax)
        fig.suptitle('Few-Shot Training Feasibility (Existing benchmark Manifests)'); save_figure(fig,'16_few_shot_support' if j==0 else f'16_few_shot_support_p{j+1:02d}',['df_phase11_few_shot_support','df_phase11_few_shot_summary'],'Complete classes by requested shot count and seed','TRAIN only')
display(df_phase11_historical_reference)
display(df_phase11_few_shot_summary)

# Original notebook cell 17
# Images are loaded only for galleries. Validate their exact frozen SHA-256 before decoding.
# Use full native aspect ratio, fixed grayscale display limits, and visible axes borders.
obs_index=df_test.set_index('observation_id',drop=False)

def image_title(row,extra=None):
    o=obs_index.loc[row.observation_id]
    label=o.proposed_subtype if pd.notna(o.proposed_subtype) else o.mt_elaborated_type
    if pd.isna(label): label=o.ais_ship_type_group
    label=str(label) if pd.notna(label) else 'Unspecified class'
    def fm(v): return f'{float(v):g}' if pd.notna(v) else 'N/A'
    return '\n'.join([textwrap.fill(label,24),f'{row.product_type} | {row.resolved_polarization} | {fm(row.image_width_px)}×{fm(row.image_height_px)} px',f'AIS L {fm(o.ais_length_m)} m | W {fm(o.ais_width_m)} m',extra or f'Quality {fm(o.test_metadata_quality_score)}/10'])

def draw_image(ax,row,figure,panel,extra=None,record=True):
    audit=dict(figure=figure,panel=panel,image_id=row.image_id,observation_id=row.observation_id,representation=row.image_representation,polarization=row.resolved_polarization,filepath=str(row.filepath),expected_sha256=row.file_sha256,actual_sha256=None,status='failed',error=None)
    ax.set_xticks([]); ax.set_yticks([]); ax.grid(False)
    for sp in ax.spines.values(): sp.set_visible(True); sp.set_color('#BBBBBB'); sp.set_linewidth(.6)
    try:
        assert row.observation_id in TEST_IDS and row.split=='test','Non-TEST gallery member'
        raw=Path(row.filepath).read_bytes(); digest=hashlib.sha256(raw).hexdigest(); audit['actual_sha256']=digest
        if digest!=row.file_sha256: raise ValueError('Source image SHA-256 mismatch')
        with Image.open(io.BytesIO(raw)) as im:
            im.load(); assert im.size==(int(row.image_width_px),int(row.image_height_px)), 'Native image shape changed'
            if row.image_representation=='Patch_RGB': ax.imshow(np.asarray(im.convert('RGB')),interpolation='nearest',aspect='equal')
            else: ax.imshow(np.asarray(im.convert('L')),cmap='gray',vmin=0,vmax=255,interpolation='nearest',aspect='equal')
        audit['status']='ok'
    except Exception as exc:
        audit['error']=f'{type(exc).__name__}: {exc}'; ax.text(.5,.5,textwrap.fill(audit['error'],28),transform=ax.transAxes,ha='center',va='center',fontsize=8,color='#A33A25')
    ax.set_title(image_title(row,extra),fontsize=CONFIG['gallery_fontsize'],pad=8,linespacing=1.15)
    if record: visual_rows.append(audit)
    return audit

def render_gallery(rows,name,title,export=True,ncols=3):
    if rows.empty: print(f'No eligible images for {title}'); return
    if len(rows)>6:
        for start in range(0,len(rows),6):
            render_gallery(rows.iloc[start:start+6],f'{name}_p{start//6+1:02d}',f'{title} — Page {start//6+1}',export,ncols)
        return
    ncols=min(ncols,len(rows)); nrows=math.ceil(len(rows)/ncols)
    fig,axes=slide_subplots(nrows,ncols,squeeze=False)
    for ax in axes.flat: ax.axis('off')
    for panel,(ax,(_,r)) in enumerate(zip(axes.flat,rows.iterrows()),1):
        ax.axis('on'); draw_image(ax,r,name,panel,record=export)
    fig.suptitle(title,fontsize=CONFIG['gallery_title_fontsize'])
    if export: save_figure(fig,name,['df_test','df_test_images','df_phase11_visual_audit'],title,'TEST visual examples')
    else: plt.show(); plt.close(fig)

def show_test_gallery(subtype=None,product=None,dataset=None,representation='Patch_Uint8',polarization=None,n=12,seed=42,distinct_vessels=True):
    """Manual gallery inspection; does not change manifests or the static split."""
    assert isinstance(n,int) and 1<=n<=100
    d=_filter(df_test,proposed_subtype=subtype,product_type=product,dataset=dataset)
    images=_filter(df_test_images,image_representation=representation,resolved_polarization=polarization)
    if representation not in ['Patch_Uint8','Standalone_Uint8','Patch_RGB']: raise ValueError('Use a visualization representation; native numerical TIFFs are not rendered here.')
    images=images.loc[images.observation_id.isin(d.observation_id)&mask(images.flag_image_usable)].sort_values('image_id').sample(frac=1,random_state=seed).drop_duplicates('observation_id')
    if distinct_vessels: images=images.drop_duplicates('vessel_candidate_group_id')
    rows=images.head(n); render_gallery(rows,'manual_preview','TEST image inspection',export=False)
    return select_cols(rows,IMAGE_INSPECTION_COLS)

# One class example per available fine-grained subtype, plus an independent-vessel random gallery.
# Re-running this cell replaces its own manifest entries and audit rows.
# Older figure files (if fewer pages are now requested) are not part of the current manifest.
gallery_prefixes=('17_test_','18_test_','19_test_','20_test_','23_tiff_jpeg_')
figure_rows=[r for r in figure_rows if not r['figure'].startswith(gallery_prefixes)]
visual_rows=[r for r in visual_rows if not r['figure'].startswith(gallery_prefixes)]
gallery_rows=[]; gallery_class_rows=[]; tiff_jpeg_pairs=[]
if CONFIG['render_contact_sheets']:
    rng_seed=CONFIG['seed']; npp=CONFIG['gallery_classes_per_page']
    random_rows=preferred.sort_values('image_id').sample(frac=1,random_state=rng_seed).drop_duplicates('vessel_candidate_group_id').head(CONFIG['random_gallery_samples'])
    if CONFIG['render_random_gallery']: render_gallery(random_rows,'17_test_random_gallery','Representative TEST vessels — distinct candidate identities')
    eligible=df_test.loc[mask(df_test.eligible_mt_subtype)&df_test.proposed_subtype.notna()]
    all_classes=sorted(eligible.proposed_subtype.unique()); class_view=preferred.merge(eligible[['observation_id','proposed_subtype']],on='observation_id',validate='one_to_one')
    for label in all_classes:
        h=class_view.loc[class_view.proposed_subtype.eq(label)].sort_values('image_id')
        if h.empty: gallery_class_rows.append(dict(label=label,observation_id=None,image_id=None,status='no_usable_grayscale')); continue
        r=h.sample(n=1,random_state=rng_seed).iloc[0]; gallery_rows.append(r); gallery_class_rows.append(dict(label=label,observation_id=r.observation_id,image_id=r.image_id,status='selected'))
    if gallery_rows:
        examples=pd.DataFrame(gallery_rows)
        for start in range(0,len(examples),npp): render_gallery(examples.iloc[start:start+npp],f'18_test_subtype_gallery_p{start//npp+1:02d}',f'Fine-grained TEST gallery — classes {start+1}–{min(start+npp,len(examples))} of {len(examples)}')

    def pair_gallery(pairs,name,title):
        if not pairs: print(f'No eligible pairs: {title}'); return
        fig,axes=slide_subplots(len(pairs),2,squeeze=False)
        for j,(id1,id2,subtitle) in enumerate(pairs):
            a=image_index.loc[id1]; b=image_index.loc[id2]
            assert a.observation_id==b.observation_id and a.observation_id in TEST_IDS
            draw_image(axes[j,0],a,name,2*j+1,extra=textwrap.fill(f'{a.image_representation} | {subtitle}',42))
            draw_image(axes[j,1],b,name,2*j+2,extra=textwrap.fill(f'{b.image_representation} | {subtitle}',42))
        fig.suptitle(title,fontsize=CONFIG['gallery_title_fontsize']); save_figure(fig,name,['df_test_images','df_test_dual_views','df_phase11_visual_audit'],title,'TEST paired views')
    pairs=[]
    dual=df_test_dual_views.loc[mask(df_test_dual_views.flag_view_usable)&df_test_dual_views.image_representation.eq('Patch_Uint8')].copy()
    dual['_product']=dual.observation_id.map(obs_index.product_type); dual['_vessel']=dual.observation_id.map(obs_index.vessel_candidate_group_id)
    for prod in PRODUCTS:
        h=dual.loc[dual._product.eq(prod)].sort_values('view_id').sample(frac=1,random_state=rng_seed).drop_duplicates('_vessel').head(CONFIG['gallery_pairs_per_product'])
        pairs.extend([(r.image_id_1,r.image_id_2,str(r.polarization_pair)) for r in h.itertuples(index=False)])
    for start in range(0,len(pairs),2): pair_gallery(pairs[start:start+2],f'19_test_dual_polarization_p{start//2+1:02d}','Matched Dual-Polarization TEST Observations')
    pairs=[]; jpeg=df_test_images.loc[df_test_images.image_representation.eq('Standalone_Uint8')&mask(df_test_images.flag_image_usable)].copy()
    jpeg=jpeg.loc[jpeg.source_image_id.map(image_index.flag_image_usable).fillna(False)]
    for (prod,status),g in jpeg.groupby(['product_type','content_status'],dropna=False,observed=True):
        h=g.sort_values('image_id').sample(frac=1,random_state=rng_seed).drop_duplicates('observation_id').head(CONFIG['gallery_pairs_per_product'])
        pairs.extend([(r.source_image_id,r.image_id,str(status).replace('_',' ')) for r in h.itertuples(index=False)])
    tiff_jpeg_pairs=list(pairs)
    # Separate pages to avoid unusually tall publication figures.
    for start in range(0,len(pairs),2): pair_gallery(pairs[start:start+2],f'20_test_tiff_jpeg_p{start//2+1:02d}','Corresponding TIFF and JPEG TEST Views')

df_phase11_gallery_class_coverage=pd.DataFrame(gallery_class_rows,columns=['label','observation_id','image_id','status'])
df_phase11_visual_audit=pd.DataFrame(visual_rows,columns=['figure','panel','image_id','observation_id','representation','polarization','filepath','expected_sha256','actual_sha256','status','error'])
print('Gallery sample occurrences:',len(df_phase11_visual_audit),'| Failures:',int(df_phase11_visual_audit.status.eq('failed').sum()))
if len(df_phase11_visual_audit): display(df_phase11_visual_audit.loc[df_phase11_visual_audit.status.ne('ok')])

# All usable metadata-matched TEST TIFF/JPEG pairs. The gallery is not a sampling restriction.
# Same shape is necessary, not sufficient, for pixel correspondence; no registration is assumed.
transfer_rows=[]; transfer_audit=[]; joint_rows=[]; residual_rows=[]
pooled={prod:np.zeros((256,256),dtype=np.int64) for prod in PRODUCTS}
transfer_candidates=[]
if CONFIG['render_tiff_jpeg_transfer']:
    jpeg=df_test_images.loc[df_test_images.image_representation.eq('Standalone_Uint8')&mask(df_test_images.flag_image_usable)].copy()
    jpeg=jpeg.loc[mask(jpeg.source_image_id.map(image_index.flag_image_usable))]
    for r in jpeg.itertuples(index=False):
        a=image_index.loc[r.source_image_id]
        if a.image_representation!='Patch_Uint8': raise ValueError('Unexpected source image representation')
        transfer_candidates.append((r.source_image_id,r.image_id,str(r.content_status)))
    sampled_ids={b for a,b,status in tiff_jpeg_pairs}
    for idx,(id1,id2,status) in enumerate(transfer_candidates,1):
        a=image_index.loc[id1]; b=image_index.loc[id2]
        rec=dict(tiff_image_id=id1,jpeg_image_id=id2,observation_id=a.observation_id,product_type=a.product_type,content_status=status,status='failed',pixels=0,error=None)
        try:
            assert a.observation_id==b.observation_id and a.observation_id in TEST_IDS
            assert a.product_type==b.product_type and a.resolved_polarization==b.resolved_polarization
            x=read_verified_gray(a); y=read_verified_gray(b)
            if x.shape!=y.shape: rec['status']='shape_mismatch_skipped'
            else:
                joint=np.bincount(x.ravel().astype(np.int32)*256+y.ravel(),minlength=65536).reshape(256,256)
                pooled[a.product_type]+=joint
                # Retain v2 per-pair table for gallery samples, not all files.
                if id2 in sampled_ids:
                    for level in np.flatnonzero(joint.sum(axis=1)):
                        count=int(joint[level].sum()); cum=np.cumsum(joint[level]); p10,p50,p90=[int(np.searchsorted(cum,max(1,math.ceil(q*count)))) for q in [.1,.5,.9]]
                        transfer_rows.append(dict(tiff_image_id=id1,jpeg_image_id=id2,observation_id=a.observation_id,product_type=a.product_type,content_status=status,tiff_intensity=int(level),pixels=count,jpeg_p10=p10,jpeg_median=p50,jpeg_p90=p90))
                rec.update(status='ok',pixels=int(x.size))
        except Exception as e: rec['error']=f'{type(e).__name__}: {e}'
        transfer_audit.append(rec)
        if idx%500==0: print(f'Matched pixel comparison: {idx:,}/{len(transfer_candidates):,}')
df_phase11_tiff_jpeg_transfer=pd.DataFrame(transfer_rows,columns=['tiff_image_id','jpeg_image_id','observation_id','product_type','content_status','tiff_intensity','pixels','jpeg_p10','jpeg_median','jpeg_p90'])
df_phase11_transfer_audit=pd.DataFrame(transfer_audit,columns=['tiff_image_id','jpeg_image_id','observation_id','product_type','content_status','status','pixels','error'])
for prod,joint in pooled.items():
    for x,y in zip(*np.nonzero(joint)):
        joint_rows.append(dict(product_type=prod,tiff_intensity=int(x),jpeg_intensity=int(y),pixels=int(joint[x,y])))
    # Quantiles of actual residuals, not JPEG quantiles minus bin midpoint.
    for view,step,stop in [('full',CONFIG['transfer_residual_bin_width'],256),('dark',2,64)]:
        assert step>0
        for low in range(0,stop,step):
            high=min(low+step,stop); sub=joint[low:high]; xx,yy=np.nonzero(sub); counts=sub[xx,yy]
            n=int(counts.sum()); residual_hist=np.zeros(511,np.int64)
            np.add.at(residual_hist,yy-(xx+low)+255,counts)
            cdf=np.cumsum(residual_hist)
            p=[int(np.searchsorted(cdf,max(1,math.ceil(q*n))))-255 if n else np.nan for q in [.1,.5,.9]]
            residual_rows.append(dict(product_type=prod,view=view,tiff_bin_lower=low,tiff_bin_upper_exclusive=high,tiff_bin_center=(low+high-1)/2,pixels=n,residual_p10=p[0],residual_median=p[1],residual_p90=p[2]))
df_phase11_transfer_joint_counts=pd.DataFrame(joint_rows,columns=['product_type','tiff_intensity','jpeg_intensity','pixels'])
df_phase11_transfer_residuals=pd.DataFrame(residual_rows,columns=['product_type','view','tiff_bin_lower','tiff_bin_upper_exclusive','tiff_bin_center','pixels','residual_p10','residual_median','residual_p90'])
if len(df_phase11_transfer_joint_counts):
    from matplotlib.colors import LogNorm
    fig,axes=slide_subplots(1,2,sharex=True,sharey=True)
    # Conditional distribution per TIFF intensity, log color highlights rare outcomes.
    for ax,prod in zip(axes,PRODUCTS):
        joint=pooled[prod]; den=joint.sum(axis=1,keepdims=True)
        p=np.divide(joint,den,out=np.zeros_like(joint,dtype=float),where=den>0)
        img=ax.imshow(np.ma.masked_less_equal(p.T,0),origin='lower',extent=(-.5,255.5,-.5,255.5),cmap='viridis',norm=LogNorm(vmin=1e-5,vmax=1),interpolation='nearest',aspect='equal')
        ax.plot([0,255],[0,255],color='#333333',lw=1.3,ls='--',label='Exact Equality')
        n_pairs=int((df_phase11_transfer_audit.product_type.eq(prod)&df_phase11_transfer_audit.status.eq('ok')).sum())
        ax.set(title=f'{prod} — {n_pairs:,} Pairs',xlabel='TIFF Intensity',ylabel='JPEG Intensity',xlim=(0,255),ylim=(0,255)); add_legend(ax,loc='upper left')
    fig.colorbar(img,ax=list(axes),label='Conditional Pixel Probability (Log Scale)',shrink=.8)
    fig.suptitle('Pooled TIFF-to-JPEG Intensity Relationships — TEST')
    save_figure(fig,'23_tiff_jpeg_transfer',['df_phase11_transfer_joint_counts','df_phase11_transfer_audit'],'Color = P(JPEG intensity | TIFF intensity), pooled across usable equal-shape pairs; probabilities below color floor share the lowest color','TEST matched pixel locations')
    fig,axes=slide_subplots(2,2,sharex='row',sharey='row')
    for row,view in enumerate(['full','dark']):
        for ax,prod in zip(axes[row],PRODUCTS):
            h=df_phase11_transfer_residuals.query('product_type==@prod and view==@view').copy()
            # Preserve unsupported bins as gaps, not interpolated curves.
            for field in ['residual_p10','residual_median','residual_p90']: h[field]=h[field].where(h.pixels.ge(CONFIG['transfer_min_bin_pixels']))
            xx=h.tiff_bin_center.to_numpy(float); med=h.residual_median.to_numpy(float); lo=h.residual_p10.to_numpy(float); hi=h.residual_p90.to_numpy(float)
            ax.fill_between(xx,lo,hi,color=COLORS[prod],alpha=.22,label='10th–90th Percentile'); ax.plot(xx,med,color=COLORS[prod],lw=2,label='Median Residual'); ax.axhline(0,color='black',ls='--',lw=1)
            ax.set(title=f'{prod} | {"Full Range" if view=="full" else "Dark-Intensity Detail"}',xlabel='TIFF Intensity',ylabel='JPEG − TIFF Intensity',xlim=(0,255 if view=='full' else 63)); add_legend(ax,fontsize=11)
    fig.suptitle('TIFF-to-JPEG Signed Intensity Residuals — TEST')
    save_figure(fig,'23b_tiff_jpeg_residuals',['df_phase11_transfer_residuals','df_phase11_transfer_audit'],'Full range and low-intensity zoom; minimum pooled bin support enforced; no assumed nonlinear transfer function','TEST matched pixel locations',separator=(axes[0],axes[1]))
print('TIFF/JPEG intensity diagnostics:',df_phase11_transfer_audit.status.value_counts().to_dict())


# Original notebook cell 20
df_phase11_figure_manifest=pd.DataFrame(figure_rows,columns=['figure','format','relative_filepath','sha256','size_bytes','population','source_tables','description'])
require_key(df_phase11_figure_manifest,['figure','format'])
checks=[]
def check(name,observed,expected): checks.append(dict(check=name,observed=int(observed),expected=int(expected),flag_matches_target=bool(observed==expected)))
check('phase10_checkpoint_unchanged',sha256_file(PHASE10_CHECKPOINT_FILE)==CP10_HASH,True)
check('static_split_lock_unchanged',sha256_file(LOCK_PATH)==LOCK_HASH,True)
check('test_observation_count',len(df_test),CONFIG['expected_test_observations'])
check('train_observation_count',len(df_train),len(O)-CONFIG['expected_test_observations'])
check('exact_locked_test_ids',len(set(df_test.observation_id)^TEST_IDS),0)
check('test_observation_uniqueness',df_test.observation_id.nunique(),len(df_test))
check('train_test_observation_overlap',len(set(df_train.observation_id)&TEST_IDS),0)
for k in ['canonical_observation_id','vessel_candidate_group_id','protocol_component_id']:
    check(k+'_overlap',len(set(df_train[k])&set(df_test[k])),0)
check('test_image_count',len(df_test_images),int(I.split.eq('test').sum()))
check('test_image_membership_errors',int((~df_test_images.observation_id.isin(TEST_IDS)).sum()),0)
check('test_dual_view_membership_errors',int((~df_test_dual_views.observation_id.isin(TEST_IDS)).sum()),0)
check('test_inspection_rows',len(df_test_inspection),len(df_test))
check('baseline_metric_agreement',int(audit._merge.eq('both').sum()),len(audit))
check('baseline_prediction_membership_errors',int((~df_phase11_baseline_predictions.observation_id.isin(TEST_IDS)).sum()),0)
check('figure_format_completeness',int(df_phase11_figure_manifest.groupby('figure').format.nunique().eq(3).sum()),df_phase11_figure_manifest.figure.nunique())
# All PNG exports must retain the PowerPoint canvas ratio (no tight cropping).
def png_is_widescreen(path):
    with Image.open(path) as im: return abs(im.width/im.height-CONFIG['slide_size'][0]/CONFIG['slide_size'][1])<.002
check('figure_widescreen_pngs',sum(png_is_widescreen(PHASE11_OUTPUT_ROOT/r.relative_filepath) for r in df_phase11_figure_manifest.loc[df_phase11_figure_manifest.format.eq('png')].itertuples(index=False)),int(df_phase11_figure_manifest.format.eq('png').sum()))
check('figure_hash_matches',sum(sha256_file(PHASE11_OUTPUT_ROOT/r.relative_filepath)==r.sha256 for r in df_phase11_figure_manifest.itertuples(index=False)),len(df_phase11_figure_manifest))
check('gallery_membership_errors',int((~df_phase11_visual_audit.observation_id.isin(TEST_IDS)).sum()),0)
check('gallery_read_decode_hash_failures',int(df_phase11_visual_audit.status.ne('ok').sum()),0)
if CONFIG['render_contact_sheets']:
    check('gallery_executed',len(df_phase11_visual_audit)>0,True)
    check('subtype_gallery_coverage',int(df_phase11_gallery_class_coverage.status.eq('selected').sum()),df_test.loc[mask(df_test.eligible_mt_subtype),'proposed_subtype'].nunique())
if CONFIG['render_radiometry']: check('radiometry_executed',radiometry_status=='rendered',True)
if CONFIG['render_pixel_radiometry']:
    expected_pixel_files=int((mask(df_test_images.flag_image_usable)&df_test_images.image_representation.isin(['Patch_Uint8','Standalone_Uint8'])).sum())
    check('pixel_histogram_file_coverage',len(df_phase11_pixel_audit),expected_pixel_files)
    check('pixel_histogram_read_failures',int(df_phase11_pixel_audit.status.ne('ok').sum()),0)
    check('pixel_histogram_count_conservation',int(df_phase11_pixel_histogram.pixels.sum()),int(df_phase11_pixel_audit.pixels.sum()))
    check('pixel_histogram_test_membership_errors',int((~df_phase11_pixel_audit.observation_id.isin(TEST_IDS)).sum()),0)
if CONFIG['render_tiff_jpeg_transfer']:
    check('transfer_pair_coverage',len(df_phase11_transfer_audit),len(transfer_candidates))
    check('transfer_pixel_count_conservation',int(df_phase11_transfer_joint_counts.pixels.sum()),int(df_phase11_transfer_audit.pixels.sum()))
    check('transfer_test_membership_errors',int((~df_phase11_transfer_audit.observation_id.isin(TEST_IDS)).sum()),0)
    check('transfer_pair_failures',int(df_phase11_transfer_audit.status.eq('failed').sum()),0)
# Assert the saved subsets are exact copies rather than rewritten observations/images.
pd.testing.assert_frame_equal(df_test,O.loc[O.split.eq('test')],check_exact=True,check_dtype=True)
pd.testing.assert_frame_equal(df_test_images,I.loc[I.split.eq('test')],check_exact=True,check_dtype=True)
pd.testing.assert_frame_equal(df_test_dual_views,V.loc[V.split.eq('test')],check_exact=True,check_dtype=True)
check('exact_test_tables_preserved',1,1)
df_phase11_readiness=pd.DataFrame(checks)
df_phase11_review_metrics=pd.DataFrame([
    ('train_observations',len(df_train)),('test_observations',len(df_test)),('test_canonical_groups',df_test.canonical_observation_id.nunique()),('test_vessel_groups',df_test.vessel_candidate_group_id.nunique()),('test_images',len(df_test_images)),('usable_test_images',int(mask(df_test_images.flag_image_usable).sum())),('test_dual_views',len(df_test_dual_views)),('usable_test_dual_views',int(mask(df_test_dual_views.flag_view_usable).sum())),('test_metadata_quality_exceptions',len(df_test_quality_review)),('test_subtypes',df_test.loc[mask(df_test.eligible_mt_subtype),'proposed_subtype'].nunique()),('acquisition_overlap',len(set(df_train.split_group_acquisition_id)&set(df_test.split_group_acquisition_id))),('figure_count',df_phase11_figure_manifest.figure.nunique()),('figure_files',len(df_phase11_figure_manifest)),('gallery_samples',len(df_phase11_visual_audit)),('gallery_failures',int(df_phase11_visual_audit.status.ne('ok').sum())),('contact_sheets_requested',int(CONFIG['render_contact_sheets'])),('radiometry_requested',int(CONFIG['render_radiometry']))],columns=['metric','value'])
display(df_phase11_readiness); display(df_phase11_review_metrics)

# Original notebook cell 22
PRIMARY=['df_test','df_test_images','df_test_dual_views','df_test_splits','df_test_inspection','df_test_quality_review','df_test_annotation_review','df_test_class_inspection','df_phase11_geometry','df_phase11_annotation_pairs','df_phase11_grayscale','df_phase11_baseline_predictions','df_phase11_pixel_histogram','df_phase11_tiff_jpeg_transfer','df_phase11_target_histograms','df_phase11_transfer_joint_counts','df_phase11_transfer_residuals']
REPORTS=['df_phase11_population','df_phase11_class_support','df_phase11_quality','df_phase11_score_distribution','df_phase11_image_support','df_phase11_representation_support','df_phase11_target_summary','df_phase11_annotation_summary','df_phase11_sensor_summary','df_phase11_crop_summary','df_phase11_baseline_metrics','df_phase11_baseline_ci','df_phase11_few_shot_support','df_phase11_few_shot_summary','df_phase11_historical_reference','df_phase11_gallery_class_coverage','df_phase11_visual_audit','df_phase11_figure_manifest','df_phase11_readiness','df_phase11_review_metrics','df_phase11_crop_reference','df_phase11_pixel_audit','df_phase11_transfer_audit','df_phase11_joint_geometry_fit']
PHASE11_TABLES={n:globals()[n] for n in PRIMARY+REPORTS}
for r in df_phase11_figure_manifest.itertuples(index=False): assert set(r.source_tables.split(';'))<=set(PHASE11_TABLES), r.figure
exports=[]
if _run_config.export_csv:
    for name,frame in PHASE11_TABLES.items():
        path=PHASE11_OUTPUT_ROOT/('dataframes' if name in PRIMARY else 'reports')/f'{name}.csv'
        frame.to_csv(path,index=False,encoding='utf-8-sig')
        back=pd.read_csv(path,encoding='utf-8-sig',low_memory=False)
        assert back.shape==frame.shape and list(back.columns)==list(frame.columns),name
        exports.append(dict(dataframe=name,relative_filepath=path.relative_to(PHASE11_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),sha256=sha256_file(path)))
checkpoint=dict(phase=11,checkpoint_version='1.0',implementation_revision='3_widescreen_publication_visualization',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,visualization_config=CONFIG,experiment_config=EXPERIMENT_CONFIG,**parent_hashes,static_split_lock_sha256=LOCK_HASH,active_protocols=[PROTOCOL],split_assigned=True,structural_ready=bool(df_phase11_readiness.flag_matches_target.all()),dataframes=PHASE11_TABLES)
path=PHASE11_OUTPUT_ROOT/'opensarship_visualization.json.gz'; write_checkpoint(checkpoint,path,compression='gzip')
back=read_checkpoint(path,compression='gzip')
for name,frame in PHASE11_TABLES.items(): pd.testing.assert_frame_equal(frame,back['dataframes'][name],check_exact=True,check_dtype=True)
del back
manifest={k:v for k,v in checkpoint.items() if k!='dataframes'}
manifest.update(checkpoint=path.name,checkpoint_sha256=sha256_file(path),exports=exports,csv_files_validated=len(exports),checkpoint_exact_matches=len(PHASE11_TABLES),figure_files=len(figure_rows))
(PHASE11_OUTPUT_ROOT/'export_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
assert sha256_file(PHASE10_CHECKPOINT_FILE)==CP10_HASH and sha256_file(LOCK_PATH)==LOCK_HASH
print('Validated CSV exports:',len(exports),'| Exact checkpoint matches:',len(PHASE11_TABLES))
print('Figures:',df_phase11_figure_manifest.figure.nunique(),'| Figure files:',len(figure_rows))
print('Output:',PHASE11_OUTPUT_ROOT,'| Structural readiness:',checkpoint['structural_ready'])
assert checkpoint['structural_ready'],'Review the exported readiness and visual audit reports.'
