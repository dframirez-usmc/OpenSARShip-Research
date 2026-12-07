import hashlib
import json
from pathlib import Path
import sys
import pandas as pd
import pytest
from opensarship.filenames import (image_id, propose_image, plan_filenames,
    ACQUISITION_IMAGE_PATTERN, UINT8_FILENAME_PATTERN, FORMATTED_LABELS)

SCENE='S1A_IW_GRDH_1SSV_20150226T095416_20150226T095441_004793_005F4B_6B09'
OBS=SCENE+'_x12_y34'
SHA=hashlib.sha256(b'example').hexdigest()
DS='OpenSARShip-2'; JPEG='OpenSARShip-uint8'


def obs():
    return dict(observation_id=OBS,xml_record_id='xml|1',scene_id=SCENE,center_x=12,center_y=34,
                patch_filename_ship_type='Other Type',ais_ship_type_group='Other Type',mt_elaborated_type='Cargo',ais_length_m=87,ais_width_m=13)


def img(rep,name,pol='VV',source=None,ds=DS,cls='Other Type',**kw):
    relative=f'{SCENE}/{rep}/{name}' if ds==DS else f'Other_Type/{name}'
    i=image_id(ds,relative)
    return dict(dataset=ds,relative_path=relative,filename=name,file_sha256=SHA,file_status='ok',
                image_id=i,source_image_id=source or i,observation_id=OBS,xml_record_id='xml|1',scene_id=SCENE,
                image_representation=rep,resolved_polarization=pol,resolved_polarization_source='scene_id_inferred',
                polarization_code='SV',filename_ship_type=cls,content_status='exact_native_grayscale',
                source_image_link_status='metadata_supported_candidate',**kw)


def test_source_proposals_preserve_coordinate_tokens_and_raw_class():
    row=img('Patch_Uint8','Visual_Other Type_x0012_y0034.png')
    name,reasons,review=propose_image(row,obs())
    assert name=='Visual_Other_Type_x0012_y0034_VV.png' and not review
    assert FORMATTED_LABELS[ACQUISITION_IMAGE_PATTERN.fullmatch(Path(name).stem)['filename_ship_type']]=='Other Type'
    assert propose_image(img('Patch','Other Type_x12_y34.tif',None),obs())[0]=='Other_Type_x12_y34.tif'
    assert propose_image(img('Patch_RGB','Other Type_x12_y34_vv.png'),obs())[0]=='Other_Type_x12_y34_VV.png'
    wrong=img('Patch_RGB','Other Type_x12_y34_vh.png')
    assert 'explicit_polarization_disagrees' in propose_image(wrong,obs())[2]
    wrong=img('Patch_RGB','Other Type_x12_y34.png'); wrong['polarization_code']='DV'
    assert 'unresolved_visual_polarization' in propose_image(wrong,obs())[2]


def test_jpeg_numeric_suffix_requires_metadata_and_preserves_integers():
    row=img('Standalone_Uint8','0012_0034_087_013_y0034.jpg',ds=JPEG,
            filename_int_1=12,filename_int_2=34,filename_int_3=87,filename_int_4=13)
    assert propose_image(row,obs())[0]=='0012_0034_087_013_VV.jpg'
    row['content_status']='low_information'
    assert 'jpeg_native_content_requires_review' in propose_image(row,obs())[2]
    row['source_image_link_status']='unresolved_structure'
    assert propose_image(row,obs())[0]==row['filename']
    row['source_image_link_status']='metadata_supported_candidate'; row['filename']='0012_0034_087_013_y999.jpg'
    assert 'unverified_numeric_jpeg_suffix' in propose_image(row,obs())[2]


def fixture():
    a=img('Patch_Uint8','Visual_Other Type_x12_y34.png')
    b=img('Standalone_Uint8','12_34_87_13_y34.jpg',ds=JPEG,source=a['image_id'],
          filename_int_1=12,filename_int_2=34,filename_int_3=87,filename_int_4=13)
    c=dict(dataset=DS,relative_path=f'{SCENE}/Metedata.xml',source_sha256=SHA,scene_id=SCENE,parse_status='success',xml_role='acquisition')
    d=dict(dataset=DS,relative_path=f'{SCENE}/Ship.xml',source_sha256=SHA,scene_id=SCENE,parse_status='success',xml_role='ship')
    e=dict(dataset=DS,relative_path=f'{SCENE}/ReadMe.pdf',sha256=SHA)
    inv=[dict(dataset=r['dataset'],relative_path=r['relative_path'],filename=Path(r['relative_path']).name,size_bytes=7) for r in [a,b,c,d,e]]
    return tuple(map(pd.DataFrame,(inv,[a,b],[obs()],[c,d],[e])))


def test_plan_preserves_associations_and_reports_hypothetical_ids():
    frames=fixture(); plan=plan_filenames(*frames)
    assert len(plan)==5 and (plan.status=='proposed').sum()==3
    assert set(plan.sha256)=={SHA}
    p=plan.loc[plan.representation.eq('Patch_Uint8')].iloc[0]
    j=plan.loc[plan.representation.eq('Standalone_Uint8')].iloc[0]
    assert p.proposed_image_id==j.proposed_source_image_id
    assert j.original_source_image_id==p.original_image_id
    assert p.proposed_image_id!=p.original_image_id
    assert p.observation_id==j.observation_id==OBS
    assert plan.loc[plan.original_filename.eq('Metedata.xml'),'proposed_filename'].item()=='Metadata.xml'
    assert plan.loc[plan.original_filename.eq('Ship.xml'),'status'].item()=='unchanged'
    assert plan.loc[plan.original_filename.eq('ReadMe.pdf'),'status'].item()=='unchanged'


def test_portable_collision_and_incomplete_population():
    frames=fixture()
    target=f'{SCENE}/METADATA.XML'
    plan=plan_filenames(*frames,occupied_paths=[(DS,target)])
    assert plan.loc[plan.original_filename.eq('Metedata.xml'),'status'].item()=='blocked'
    bad=list(frames); bad[0]=bad[0].iloc[:-1]
    with pytest.raises(ValueError,match='exactly cover'): plan_filenames(*bad)
    bad=list(frames); bad[3]=bad[3].copy(); bad[3].loc[0,'parse_status']='repaired'
    with pytest.raises(ValueError,match='XML still requires repair'): plan_filenames(*bad)


def test_case_only_change_is_not_a_collision():
    frames=list(fixture()); images=frames[1].copy(); inventory=frames[0].copy()
    old=images.loc[0,'relative_path']; name='Visual_Other_Type_x12_y34_vv.png'
    new=str(Path(old).parent / name).replace('\\','/'); iid=image_id(DS,new)
    images.loc[0,['relative_path','filename','image_id','source_image_id']]=[new,name,iid,iid]
    images.loc[1,'source_image_id']=iid
    inventory.loc[0,['relative_path','filename']]=[new,name]
    frames[0]=inventory; frames[1]=images
    plan=plan_filenames(*frames)
    row=plan.loc[plan.original_relative_path.eq(new)].iloc[0]
    assert row.status=='proposed' and row.proposed_filename.endswith('_VV.png')


def test_cli_uses_fresh_etl_and_is_read_only(tmp_path,monkeypatch):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    import opensarship.standardization as cli
    frames=fixture(); inv,images,observations,xml,docs=frames
    for name in ('OpenSARShip_1','OpenSARShip_2','OpenSARShip_uint8'):
        (tmp_path/'dataset'/name).mkdir(parents=True)
    (tmp_path/'reports').mkdir()
    for r in inv.itertuples(index=False):
        p=tmp_path/'dataset'/r.dataset.replace('-','_')/r.relative_path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b'<root/>' if p.suffix=='.xml' else b'example')
    before={str(p):p.read_bytes() for p in (tmp_path/'dataset').rglob('*') if p.is_file()}
    # The CLI orchestration test stubs only the expensive full ETL; its audit,
    # inventory, strict XML, format checks and output logic execute normally.
    for c in ('resolved_polarization_source','polarization_code','source_image_link_status','content_status','filename_int_1','filename_int_2','filename_int_3','filename_int_4'):
        assert c in images
    for c in ('sar_manual_length_m','mt_length_overall_m','mt_breadth_extreme_m'):
        observations[c]=None
    characteristics=pd.DataFrame(dict(image_id=images.image_id,decode_status='ok',source_hash_status='match',image_format=['PNG','JPEG'],image_width_px=[2,2],image_height_px=[2,2],image_channel_count=[1,1],native_dtype=['uint8','uint8']))
    calls=[]
    def run(cfg,resume):
        assert not resume and 'filename_audit' in str(cfg.output_root)
        calls.append(cfg.output_root)
        for i in range(2,10):
            p=cfg.checkpoint(i); p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b'checkpoint')
        return {'df_compiled_images':images,'df_compiled':observations}
    def load(cfg,phase,names):
        return {2:{'df_files':inv},3:{'df_xml_parse_audit':xml,'df_documentation_hashes':docs},8:{'df_image_characteristics':characteristics}}[phase]
    monkeypatch.setattr(cli,'run_etl',run); monkeypatch.setattr(cli,'load_tables',load)
    assert cli.main(['--root',str(tmp_path),'--audit-only'])==0
    assert cli.main(['--root',str(tmp_path)])==0
    assert len(set(calls))==2
    after={str(p):p.read_bytes() for p in (tmp_path/'dataset').rglob('*') if p.is_file()}
    assert before==after
    for p in (tmp_path/'reports'/'filename_standardization').glob('run-*/filename_summary.json'):
        summary=json.loads(p.read_text()); assert summary['complete'] and summary['dataset_modified'] is False
        assert summary['changed_filename_candidates']==3
        assert (p.parent/'filename_proposals.csv').is_file()
