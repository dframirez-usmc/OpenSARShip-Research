"""Public ETL, static benchmark, and read-only exploratory visualization API."""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
import gc
import hashlib
import json
import runpy
import re
import sys
from time import monotonic
import pandas as pd
from .storage import read_checkpoint, export_parquet
from .runtime import SHOW_TABLES, PROGRESS, COLOR, STAGE_NAMES, status, timed_operation, log

STAGES={2:'inventory',3:'xml_audit',4:'metadata',5:'association',6:'redundancy',7:'compiled',8:'characterization',9:'population',10:'benchmark',11:'visualization'}
DATASETS=('OpenSARShip-1','OpenSARShip-2','OpenSARShip-uint8')
PACKAGE_ROOT=Path(__file__).resolve().parent

def _stage_number(stage):
    if isinstance(stage,str):
        try: return next(k for k,v in STAGES.items() if v==stage)
        except StopIteration: raise ValueError(f"Unknown processing stage: {stage}") from None
    if stage not in STAGES: raise ValueError(f"Unknown processing stage: {stage}")
    return stage

def sha256_file(path):
    with Path(path).open('rb') as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(1024**2),b''): h.update(block)
    return h.hexdigest()

def _fingerprint(phase):
    files=[PACKAGE_ROOT/'stages'/f'{STAGES[phase]}.py',PACKAGE_ROOT/'storage.py',PACKAGE_ROOT/'validation.py']
    if phase==2: files.extend([PACKAGE_ROOT/'products.py', PACKAGE_ROOT/'source_inventory.py'])
    if phase in (2,5,7): files.append(PACKAGE_ROOT/'filenames.py')
    if phase in (3,4) and (PACKAGE_ROOT/'xml.py').is_file(): files.append(PACKAGE_ROOT/'xml.py')
    if phase in (8,10): files.append(PACKAGE_ROOT/'image_eligibility.py')
    if phase==10: files.extend([PACKAGE_ROOT/'quality.py',PACKAGE_ROOT/'selection.py',PACKAGE_ROOT/'research_catalog.py'])
    return {p.name:sha256_file(p) for p in files}

@dataclass(frozen=True)
class RunConfig:
    data_root: Path | str
    output_root: Path | str = Path('enhancements/outputs/eda')
    code_root: Path | str = field(default_factory=Path.cwd)
    dataset_paths: Mapping[str,Path | str] | None = None
    class_allowlist: Mapping[str,list[str]] = field(default_factory=dict)
    reference_policy: str = 'warn'
    export_csv: bool = False
    progress_bars: bool = True
    color_logs: bool = True
    reference_profile: str = 'standardized_consolidated'
    canonical_inventory: bool = False
    benchmark_version: str = 'v1'
    def _validate_policy(self):
        from .validation import REFERENCE_PROFILES
        if self.reference_profile not in REFERENCE_PROFILES: raise ValueError(f'reference_profile must be one of {REFERENCE_PROFILES}')
        if self.reference_policy not in ('warn','strict','off'): raise ValueError('reference_policy must be warn, strict or off')
    def __post_init__(self):
        self._validate_policy()
        if not re.fullmatch(r'(?:split_)?v[1-9][0-9]*', self.benchmark_version):
            raise ValueError('Benchmark version must be v1, v2, etc.')
        if self.canonical_inventory and self.reference_profile != 'standardized_consolidated':
            raise ValueError('Canonical inventory requires standardized_consolidated profile')
        for name in ('data_root','output_root','code_root'):
            object.__setattr__(self,name,Path(getattr(self,name)).expanduser().resolve())
        # Prefer the normalized setup layout when present; preserve legacy keys.
        if self.dataset_paths is None:
            normalized={n:self.data_root/n.replace('-', '_') for n in DATASETS}
            legacy={n:self.data_root/n for n in DATASETS}
            if not self.canonical_inventory and all(p.is_dir() for p in normalized.values()) and all(p.is_dir() for p in legacy.values()):
                raise ValueError('Both legacy and normalized source directories exist; supply dataset_paths explicitly')
            paths=normalized if self.canonical_inventory or all(p.is_dir() for p in normalized.values()) else legacy
        else:
            paths=self.dataset_paths
        if set(paths)!=set(DATASETS): raise ValueError(f'dataset_paths must have keys {DATASETS}')
        object.__setattr__(self,'dataset_paths',{n:Path(paths[n]).expanduser().resolve() for n in DATASETS})
        object.__setattr__(self,'class_allowlist',{str(k):list(v) for k,v in self.class_allowlist.items()})
        for p in self.dataset_paths.values():
            if self.output_root==p or p in self.output_root.parents:
                raise ValueError('Output directory must not be inside a source dataset directory')
    def checkpoint(self,phase):
        phase=_stage_number(phase)
        folder=self.output_root/STAGES[phase]
        if phase==10 and self.benchmark_version!='v1':
            folder=self.output_root/'benchmark_versions'/self.benchmark_version
        if phase==11 and self.benchmark_version!='v1':
            folder=self.output_root/'visualization_versions'/self.benchmark_version
        if phase==2: folder=folder/'checkpoints'
        return folder/f'opensarship_{STAGES[phase]}.json.gz'
    def verify_sources(self):
        for k,p in self.dataset_paths.items():
            if not p.is_dir(): raise FileNotFoundError(f'{k}: {p}')
        if len(set(self.dataset_paths.values()))!=3: raise ValueError('Dataset directories must be distinct')
    @classmethod
    def from_output(cls,output_root):
        root=Path(output_root).expanduser().resolve()
        meta=read_checkpoint(root/'inventory/checkpoints/opensarship_inventory.json.gz',names=[])['configuration']
        if Path(meta['output_root']).resolve()!=root: raise ValueError('Output directory moved; use original root or rebuild ETL')
        return cls(meta['data_root'],root,meta['code_root'],meta['dataset_paths'],
                   reference_policy=meta.get('reference_policy','warn'),export_csv=meta.get('export_csv',False),
                   reference_profile=meta.get('reference_profile','original'),
                   canonical_inventory=meta.get('canonical_inventory',False))

def _receipt(config,phase): return config.checkpoint(phase).with_suffix('.receipt.json')

def _identity(config,phase,options):
    import numpy, scipy, matplotlib, PIL, tifffile
    return {'phase':phase,'reference_policy':config.reference_policy,'reference_profile':config.reference_profile,'canonical_inventory':config.canonical_inventory,'export_csv':config.export_csv,'source_code':_fingerprint(phase),'options':options,
            'dataset_paths':{k:str(v) for k,v in config.dataset_paths.items()},'output_root':str(config.output_root),
            'class_allowlist':dict(config.class_allowlist) if phase==10 else {},
            'versions':{'python':sys.version.split()[0],'pandas':pd.__version__,'numpy':numpy.__version__,'scipy':scipy.__version__,
                        'matplotlib':matplotlib.__version__,'pillow':PIL.__version__,'tifffile':tifffile.__version__},
            'parent_hashes':{str(p):sha256_file(config.checkpoint(p)) for p in range(2,phase)}}

# v0.8.0 -> v0.9.0 inventory change affects print statements only.
_INVENTORY_LOG_ONLY_TRANSITION=('2896cd669560177519605645b05e2bfb87d22585a891beef751f8dbc96d1c4a5','d5927a5312566f5713d91404e546f26c41654e45d4f5915a2b3d2eeec6584bae')


_INVENTORY_LOG_ONLY_CRLF_TRANSITION=('4361e006b8f53ade1cf11d03dc674d4d2d70c8534bfba8dd3399a78babc780f2','d062b4aa1d57a22c3253ae601153442d3fc0a5c43de81dd3fa7d92853f75d7ae')


def checkpoint_identity_matches(previous,current):
    if previous==current: return True
    if previous.get('phase')!=2 or current.get('phase')!=2: return False
    old_set={_INVENTORY_LOG_ONLY_TRANSITION[0],_INVENTORY_LOG_ONLY_CRLF_TRANSITION[0]}
    new_set={_INVENTORY_LOG_ONLY_TRANSITION[1],_INVENTORY_LOG_ONLY_CRLF_TRANSITION[1]}
    old=previous.get('source_code',{}).get('inventory.py')
    new=current.get('source_code',{}).get('inventory.py')
    if old not in old_set or new not in new_set: return False
    migrated={**previous,'source_code':{**previous['source_code'],'inventory.py':new}}
    return migrated==current


def _verify_checkpoint(config,phase):
    path=config.checkpoint(phase); receipt=_receipt(config,phase)
    if not receipt.is_file(): raise FileNotFoundError(f'No completed stage receipt: {receipt}')
    meta=json.loads(receipt.read_text(encoding='utf-8'))
    if meta['checkpoint_sha256']!=sha256_file(path): raise ValueError(f'Checkpoint hash mismatch: {path}')
    if meta['identity']['parent_hashes']!={str(p):sha256_file(config.checkpoint(p)) for p in range(2,phase)}: raise ValueError(f'Ancestor hash mismatch: {STAGE_NAMES[phase]}')
    if phase==10:
        lock=config.checkpoint(10).parent/'static_split_lock.json'
        if meta.get('split_lock_sha256')!=sha256_file(lock): raise ValueError('Frozen split lock hash mismatch')
    return meta

def _run_stage(config,phase,options=None,*,resume=True,show_tables=False):
    # These stages preserve the audited notebook cell order and assertions, while
    # fresh namespaces avoid cross-phase global-variable contamination.
    if not __debug__: raise RuntimeError('Do not run with Python -O: research validation uses assertions')
    options=json.loads(json.dumps(dict(options or {}))); path=config.checkpoint(phase); receipt=_receipt(config,phase)
    identity=_identity(config,phase,options)
    if resume and receipt.is_file():
        previous=_verify_checkpoint(config,phase)
        if not checkpoint_identity_matches(previous['identity'],identity):
            raise ValueError(f'{STAGE_NAMES[phase]} configuration/code changed. Use a fresh output root to rebuild without altering a frozen benchmark.')
        print(f'{STAGE_NAMES[phase]}: verified existing checkpoint',flush=True)
        t=COLOR.set(config.color_logs)
        try: status('Data check','PASSED')
        finally: COLOR.reset(t)
        return
    if receipt.exists() and phase!=11:
        raise FileExistsError(f'{STAGE_NAMES[phase]} already complete; use a new output root')
    print(f'Processing: {STAGE_NAMES[phase]}',flush=True)
    token=SHOW_TABLES.set(show_tables)
    progress_token=PROGRESS.set(config.progress_bars)
    color_token=COLOR.set(config.color_logs)
    import matplotlib.pyplot as plt
    try:
        with plt.rc_context(), timed_operation(STAGE_NAMES[phase]):
            namespace=runpy.run_module(f'opensarship.stages.{STAGES[phase]}',init_globals={'_run_config':config,'_stage_options':options},run_name=f'__opensarship_{STAGES[phase]}__')
            del namespace
        print('Verifying saved checkpoint and structural readiness.',flush=True)
        meta=read_checkpoint(path,names=[])
        if phase>=3:
            key=f'df_phase{phase}_readiness'
            audit=read_checkpoint(path,names=[key])['dataframes'][key]
            ready=audit['flag_matches_target']
            if ready.empty or not ready.notna().all() or not ready.eq(True).all():
                for row in audit.loc[~ready.eq(True).fillna(False)].to_dict('records'):
                    print(f"Failed check: {row['check']}",flush=True)
                    print(f"Observed: {row['observed']}",flush=True)
                    print(f"Required: {row.get('expected',row.get('expected_or_review_target'))}",flush=True)
                raise RuntimeError(f'{STAGE_NAMES[phase]} readiness failed')
        if phase>=4 and not meta.get('structural_ready'): raise RuntimeError(f'{STAGE_NAMES[phase]} structural readiness failed. Inspect checkpoint audit tables.')
        if phase==2:
            ready=read_checkpoint(path,names=['df_inventory_readiness'])['dataframes']['df_inventory_readiness']['flag_matches_target']
            if ready.empty or not ready.eq(True).all(): raise RuntimeError('Inventory readiness failed')
        result={'identity':identity,'checkpoint_sha256':sha256_file(path)}
        if phase==10: result['split_lock_sha256']=sha256_file(config.checkpoint(10).parent/'static_split_lock.json')
        tmp=receipt.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(receipt)
        status('Data check','PASSED')
    except BaseException:
        status('Data check','FAILED')
        raise
    finally:
        SHOW_TABLES.reset(token); PROGRESS.reset(progress_token); COLOR.reset(color_token); plt.close('all'); gc.collect()

def run_etl(config:RunConfig,*,resume=True,show_tables=False,population_options=None):
    """Run ETL, returning the observation-level and image-level compiled tables.

    Existing outputs are reused only when completed receipts match. Source files
    must remain unchanged; use a fresh output directory for a new data snapshot.
    """
    config.verify_sources()
    start=monotonic()
    print('ETL: 8 processing steps. Large image collections may take an hour or longer.',flush=True)
    for step,phase in enumerate(range(2,10),1):
        print(f'\nStep {step} of 8: {STAGE_NAMES[phase]}',flush=True)
        began=monotonic()
        _run_stage(config,phase,population_options if phase==9 else None,resume=resume,show_tables=show_tables)
        print(f'Step {step} of 8 complete ({(monotonic()-began)/60:.2f} min)',flush=True)
    print('Loading compiled observation and image tables.',flush=True)
    tables=load_compiled(config)
    print(f'ETL complete: {(monotonic()-start)/60:.2f} min elapsed',flush=True)
    return tables

def build_benchmark(config:RunConfig,*,seed=42,test_observations=1212,solver_time_limit_sec=100.,resume=True,show_tables=False,**options):
    """Create/reuse the optimized static TRAIN/TEST split (phase 10)."""
    start=monotonic()
    print("Benchmark assembly: verifying ETL lineage before optimization.",flush=True)
    with timed_operation("ETL checkpoint verification"):
        for p in range(2,10): _verify_checkpoint(config,p)
    options={**options,'seed':int(seed),'test_observations':int(test_observations),'solver_time_limit_sec':float(solver_time_limit_sec)}
    _run_stage(config,10,options,resume=resume,show_tables=show_tables)
    print("Loading frozen benchmark tables.",flush=True)
    tables=load_benchmark(config)
    print(f"Benchmark assembly complete: {(monotonic()-start)/60:.2f} min elapsed",flush=True)
    return tables

def load_compiled(config:RunConfig):
    """Compiled observation, physical image and canonical group DataFrames."""
    _verify_checkpoint(config,7)
    return read_checkpoint(config.checkpoint(7))['dataframes']

def load_research_images(config:RunConfig, *, include_excluded=False):
    """Image catalog with explicit phase-8 research exclusions (not task eligibility).

    All physical files remain accessible through load_compiled. For finalized
    task-specific samples, use build_benchmark/select_samples.
    """
    images=load_compiled(config)['df_compiled_images']
    policy=load_tables(config,8,['df_image_research_eligibility'])['df_image_research_eligibility']
    merged=images.merge(policy,on='image_id',validate='one_to_one')
    if len(merged)!=len(images) or len(policy)!=len(images): raise ValueError('Research eligibility coverage mismatch')
    return merged if include_excluded else merged.loc[~merged.flag_research_excluded].reset_index(drop=True)

def load_master(config:RunConfig):
    """Deprecated compatibility alias; use load_compiled for new code."""
    return {name.replace('df_compiled','df_master'):frame for name,frame in load_compiled(config).items()}

def load_tables(config:RunConfig,phase:int,names=None):
    """Read selected validated checkpoint tables by original notebook names."""
    phase=_stage_number(phase)
    _verify_checkpoint(config,phase)
    return read_checkpoint(config.checkpoint(phase),names=names)['dataframes']

def load_benchmark(config:RunConfig):
    """Return all Phase 10 DataFrames after checking the frozen lock."""
    return load_tables(config,10)

def render_eda(config:RunConfig,*,show_figures=True,show_tables=False,raw_images=True,**options):
    """Render Phase 11 publication figures without recomputing the split or baselines.

    Set raw_images=False for metadata-only operation. The earlier Phase 9/10
    figure files remain available through show_prior_figures().
    """
    for p in range(2,11): _verify_checkpoint(config,p)
    options={'show_figures':show_figures,**options}
    if not raw_images: options.update(render_contact_sheets=False,render_pixel_radiometry=False,render_tiff_jpeg_transfer=False,render_random_gallery=False)
    _run_stage(config,11,options,resume=False,show_tables=show_tables)
    return load_tables(config,11)

def show_prior_figures(config:RunConfig,phases=(9,10)):
    """Display existing validated PNG artifacts from the exploratory phases."""
    from IPython.display import display, Image
    for p in phases:
        frame=load_tables(config,p,[f'df_phase{p}_figure_manifest'])[f'df_phase{p}_figure_manifest']
        for row in frame.itertuples(index=False):
            path=config.checkpoint(p).parent/row.relative_filepath
            if path.suffix.lower()=='.png':
                if sha256_file(path)!=row.sha256: raise ValueError(f'Figure hash mismatch: {path}')
                display(Image(filename=str(path)))

def export_benchmark_parquet(config:RunConfig,folder=None,*,include_unusable=False):
    """Optional standalone Parquet analytics files (requires pyarrow)."""
    tables=load_benchmark(config); folder=Path(folder) if folder else config.output_root/'parquet'
    if not include_unusable:
        tables['df_experimental_images']=tables['df_experimental_images'].loc[lambda d:d.flag_image_usable].copy()
        tables['df_experimental_dual_views']=tables['df_experimental_dual_views'].loc[lambda d:d.flag_view_usable].copy()
    return {name:export_parquet(tables[name],folder/f'{name}.parquet') for name in ('df_experimental_observations','df_experimental_images','df_experimental_dual_views','df_experimental_splits')}

def select_samples(tables,*,split='train',task='mt_subtype_supported',representation='Patch_Uint8',polarization='VV'):
    """Select eligible image/label pairs from a frozen benchmark, for later VQA.

    Never use the answer columns, file paths or filename text as model features.
    The returned paths are for opening images only.
    """
    if split not in ('train','test'): raise ValueError(split)
    manifest=tables['df_experiment_task_manifest'].set_index('task')
    if task not in manifest.index: raise KeyError(task)
    row=manifest.loc[task]; fields=json.loads(row.target_fields_json); obs=tables['df_experimental_observations']; images=tables['df_experimental_images']
    chosen=images.loc[images.split.eq(split)&images.flag_image_usable&images.image_representation.eq(representation)]
    chosen=chosen.loc[chosen.resolved_polarization.eq(polarization)] if polarization is not None else chosen.loc[chosen.resolved_polarization.isna()]
    cols=['observation_id','split','image_id','filepath','relative_path','source_dataset','product_type','resolved_polarization']
    labels=obs.loc[obs.split.eq(split)&obs[row.eligibility_field],['observation_id',*fields]]
    return chosen[cols].merge(labels,on='observation_id',validate='many_to_one').sort_values('image_id').reset_index(drop=True)
