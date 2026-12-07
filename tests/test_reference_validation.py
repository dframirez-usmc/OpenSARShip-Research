from pathlib import Path
import pytest
from opensarship import RunConfig, load_tables
from opensarship.pipeline import _run_stage
from opensarship.runtime import COLOR, log, status
from opensarship.validation import REFERENCE, reference_audit, require_checks, expected_reference


def test_reference_policy_and_colored_status(tmp_path, capsys):
    observed=dict(REFERENCE['inventory']); observed['total_files']-=1
    cfg=RunConfig(tmp_path/'data',tmp_path/'output',reference_profile='original')
    report=reference_audit(cfg,'inventory',observed)
    assert report.loc[report.metric.eq('total_files'),'delta'].item()==-1
    assert 'REVIEW' in capsys.readouterr().out
    with pytest.raises(ValueError,match='reference snapshot counts differ'):
        reference_audit(RunConfig(cfg.data_root,cfg.output_root,reference_policy='strict'),'inventory',observed)
    assert reference_audit(RunConfig(cfg.data_root,cfg.output_root,reference_policy='off'),'inventory',{}).empty
    with pytest.raises(ValueError,match='structural integrity'):
        require_checks([('file count conservation',2,3)])
    token=COLOR.set(False)
    try: status('Data check','PASSED')
    finally: COLOR.reset(token)
    assert 'Data check: PASSED' in capsys.readouterr().out


def test_log_cleanup(capsys):
    log('DataFrame shape: (2, 3)')
    log('Source TIFF files without JPEG counterparts: 4,027')
    log('Source TIFF candidate coverage: 86.885%')
    log('Products: 87; observations: 15,697')
    result=capsys.readouterr().out
    assert 'shape' not in result
    assert 'reference snapshot' in result
    assert 'Products: 87\nobservations: 15,697' in result


def fixture_inventory(cfg):
    # Inventory-only smoke fixture: filename structure and associations are real;
    # bytes are placeholders, not valid images or XML for later processing stages.
    for folder,scene,xy in [
        ('OpenSARShip-1','S1A_IW_GRDH_1SDV_20150823T221233_20150823T221258_007396_00A2CA_54D0',(100,200)),
        ('OpenSARShip-2','S1A_IW_SLC__1SDV_20150823T221233_20150823T221258_007396_00A2CA_54D1',(300,400))]:
        base=cfg.dataset_paths[folder]/scene
        x,y=xy
        for rep in ['Patch','Patch_Cal','Patch_RGB','Patch_Uint8']:
            for pol in (['vh','vv'] if rep in ['Patch_RGB','Patch_Uint8'] else [None]):
                name=('Visual_' if rep=='Patch_Uint8' else '')+f'Cargo_x{x}_y{y}'+(f'_{pol}' if pol else '')+'.tif'
                f=base/rep/name; f.parent.mkdir(parents=True,exist_ok=True); f.write_bytes(b'placeholder')
        for name in ['Ship.xml','Metadata.xml','ReadMe.pdf']:
            (base/name).write_bytes(b'placeholder')
        for pol in ['vh','vv']:
            f=cfg.dataset_paths['OpenSARShip-uint8']/'Cargo'/f'{x}_{y}_50_10_{pol}.jpg'
            f.parent.mkdir(parents=True,exist_ok=True); f.write_bytes(b'placeholder')


def test_inventory_alternate_population(tmp_path):
    cfg=RunConfig(tmp_path/'data',tmp_path/'output',progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    _run_stage(cfg,2)
    tables=load_tables(cfg,'inventory',['df_inventory_reference','df_inventory_readiness','df_images'])
    assert tables['df_inventory_readiness'].flag_matches_target.all()
    assert not tables['df_inventory_reference'].flag_matches_reference.all()
    assert len(tables['df_images'])==12
    assert cfg.checkpoint('inventory').is_file()
    assert RunConfig.from_output(cfg.output_root).reference_policy=='warn'
    assert not list(cfg.output_root.rglob('*.csv'))
    _run_stage(cfg,2) # receipt verified, no repeated work


def test_inventory_strict_reference(tmp_path):
    cfg=RunConfig(tmp_path/'data',tmp_path/'output',reference_policy='strict',progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    with pytest.raises(ValueError,match='reference snapshot counts differ'):
        _run_stage(cfg,2)
    assert not cfg.checkpoint('inventory').exists()


def test_inventory_csv_opt_in(tmp_path):
    cfg=RunConfig(tmp_path/'data',tmp_path/'output',export_csv=True,progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    _run_stage(cfg,2)
    assert list(cfg.output_root.rglob('*.csv'))
    assert RunConfig.from_output(cfg.output_root).export_csv is True


def test_normalized_layout_preserves_known_uint8_class_association(tmp_path):
    data=tmp_path/'data'; data.mkdir()
    for name in ('OpenSARShip_1','OpenSARShip_2','OpenSARShip_uint8'):
        (data/name).mkdir()
    cfg=RunConfig(data,tmp_path/'output',progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    # Simulate directory syntactic cleanup while retaining original scientific label.
    for name in ('OpenSARShip-1','OpenSARShip-2'):
        for p in cfg.dataset_paths[name].rglob('Cargo_*.tif'):
            p.rename(p.with_name(p.name.replace('Cargo_', 'High speed craft_',1)))
        for p in cfg.dataset_paths[name].rglob('Visual_Cargo_*.tif'):
            p.rename(p.with_name(p.name.replace('Visual_Cargo_', 'Visual_High speed craft_',1)))
    (cfg.dataset_paths['OpenSARShip-uint8']/'Cargo').rename(cfg.dataset_paths['OpenSARShip-uint8']/'High_Speed_Craft')
    _run_stage(cfg,2)
    tables=load_tables(cfg,'inventory',['df_inventory_readiness','df_uint8','df_uint8_associations'])
    assert tables['df_inventory_readiness'].flag_matches_target.all()
    assert set(tables['df_uint8'].filename_ship_type)=={'High speed craft'}
    assert tables['df_uint8_associations'].flag_normalized_class_agreement.all()


def test_root_readme_not_interpreted_as_scene(tmp_path):
    cfg=RunConfig(tmp_path/'data',tmp_path/'output',progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    root=cfg.dataset_paths['OpenSARShip-1']
    next(root.glob('*/ReadMe.pdf')).rename(root/'ReadMe.pdf')
    _run_stage(cfg,2)
    t=load_tables(cfg,2,['df_scenes','df_files','df_inventory_readiness'])
    assert len(t['df_scenes'])==2
    assert t['df_files'].filename.eq('ReadMe.pdf').sum()==2
    assert t['df_inventory_readiness'].flag_matches_target.all()


def test_standardized_reference_profiles(tmp_path, capsys):
    old=dict(REFERENCE['inventory'])
    new=expected_reference('standardized_consolidated','inventory')
    assert new['total_files']==119660 and new['files_OpenSARShip-1']==34121
    assert new['inferred_polarizations']==0
    assert old==REFERENCE['inventory'] and old['total_files']==119700
    assert expected_reference('repaired','xml_audit')['strict_xml_parses']==174
    assert expected_reference('standardized','xml_audit')['readme_files']==41
    cfg=RunConfig(tmp_path/'data',tmp_path/'out',reference_policy='strict')
    assert reference_audit(cfg,'inventory',new).flag_matches_reference.all()
    new['total_files']-=1
    with pytest.raises(ValueError,match='reference snapshot counts differ'):
        reference_audit(cfg,'inventory',new)


def test_reference_profile_checkpoint(tmp_path):
    cfg=RunConfig(tmp_path/'data',tmp_path/'out',reference_profile='repaired',progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    _run_stage(cfg,2)
    assert RunConfig.from_output(cfg.output_root).reference_profile=='repaired'
    with pytest.raises(ValueError,match='configuration/code changed'):
        _run_stage(RunConfig(cfg.data_root,cfg.output_root,reference_profile='standardized'),2)


def test_real_inventory_stage_manifest_scope(tmp_path,monkeypatch):
    from opensarship import preparation as prep
    import hashlib
    data=tmp_path/'data'
    cfg=RunConfig(data,tmp_path/'output',canonical_inventory=True,progress_bars=False,color_logs=False)
    fixture_inventory(cfg)
    paths={p.relative_to(data).as_posix():(p.stat().st_size,hashlib.sha256(p.read_bytes()).hexdigest())
           for p in data.rglob('*') if p.is_file()}
    m=prep.PreparationManifest((),{},paths,paths)
    monkeypatch.setattr(prep,'load_preparation_manifest',lambda root:m)
    extra=next(cfg.dataset_paths['OpenSARShip-1'].glob('*/Patch'))/'unexpected.tif'
    extra.write_bytes(b'extra')
    (cfg.dataset_paths['OpenSARShip-1']/'additional.xml').write_bytes(b'malformed')
    _run_stage(cfg,2)
    tables=load_tables(cfg,2,['df_files','df_inventory_readiness'])
    assert len(tables['df_files'])==len(paths)
    assert not tables['df_files'].filename.isin(['unexpected.tif','additional.xml']).any()
    assert tables['df_inventory_readiness'].flag_matches_target.all()
    assert RunConfig.from_output(cfg.output_root).canonical_inventory
    _run_stage(cfg,2)
