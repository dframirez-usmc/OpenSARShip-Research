import hashlib
import json
from pathlib import Path
import sys
import pandas as pd
import pytest
from PIL import Image
from opensarship.filename_reports import render_jpeg_review, enrich_audit, write_proposal_reports
from opensarship.filenames import image_id
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from opensarship.filename_transaction import (make_plan, run_transaction, expected_file_count, documentation_manifest,
                                  read_audit, validate_plan, publish_exclusive)


def op(old,new,raw,publish=True,kind='rename'):
    return dict(original=old,destination=new,sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw),operation=kind,publish=publish)


def test_case_only_transaction_and_verification(tmp_path):
    root=tmp_path/'dataset'; root.mkdir(); report=tmp_path/'report'; report.mkdir()
    (root/'x_vv.tif').write_bytes(b'a')
    plan=[op('x_vv.tif','x_VV.tif',b'a')]
    def verify():
        assert [p.name for p in root.iterdir()]==['x_VV.tif']
        assert (root/'x_VV.tif').read_bytes()==b'a'
        assert (tmp_path/'work'/'0000000.original').read_bytes()==b'a'
    r=run_transaction(root,tmp_path/'work',plan,verify,report)
    assert r['complete'] and not (tmp_path/'work').exists()
    assert [p.name for p in root.iterdir()]==['x_VV.tif']


def test_verification_failure_rolls_back_every_file(tmp_path):
    root=tmp_path/'dataset'; root.mkdir(); report=tmp_path/'report'; report.mkdir()
    original={'a_vv.tif':b'1','b_vh.tif':b'2','untouched':b'3'}
    for name,raw in original.items(): (root/name).write_bytes(raw)
    def fail(): raise RuntimeError('injected ETL failure')
    with pytest.raises(RuntimeError,match='injected'):
        run_transaction(root,tmp_path/'work',[op('a_vv.tif','a_VV.tif',b'1'),op('b_vh.tif','b_VH.tif',b'2')],fail,report)
    assert {p.name:p.read_bytes() for p in root.iterdir()}==original
    assert json.loads((report/'transaction_result.json').read_text())['rolled_back']
    assert not (tmp_path/'work').exists()


def test_publication_conflict_no_overwrite(tmp_path):
    a=tmp_path/'a'; b=tmp_path/'b'; a.write_bytes(b'a'); b.write_bytes(b'b')
    with pytest.raises(FileExistsError): publish_exclusive(a,b,hashlib.sha256(b'a').hexdigest())
    assert b.read_bytes()==b'b' and a.read_bytes()==b'a'


def test_identical_readme_consolidation(tmp_path):
    root=tmp_path/'dataset'; root.mkdir(); report=tmp_path/'report'; report.mkdir()
    rows=[]; raw=b'%PDF test'
    for sub in ('scene1','scene2'):
        rel=f'{sub}/ReadMe.pdf'; p=root/'OpenSARShip_1'/rel; p.parent.mkdir(parents=True); p.write_bytes(raw)
        rows.append(dict(dataset='OpenSARShip-1',original_relative_path=rel,proposed_relative_path=rel,
                         original_filename='ReadMe.pdf',original_dataset_relative_path='OpenSARShip_1/'+rel,
                         sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw),file_kind='documentation',representation=''))
    a=pd.DataFrame(rows); plan,skip=make_plan(a,'documentation',False,True)
    assert len(plan)==2 and sum(x['publish'] for x in plan)==1 and not skip
    final=validate_plan(a,plan,root)
    assert list(final)==['OpenSARShip_1/ReadMe.pdf']
    run_transaction(root,tmp_path/'work',plan,lambda:None,report)
    (report/'documentation_consolidation.json').write_text(json.dumps(documentation_manifest(plan)))
    assert expected_file_count({'counts':{'file':2}},report,root)==1
    assert (root/'OpenSARShip_1'/'ReadMe.pdf').read_bytes()==raw
    a.loc[1,'sha256']='x'*64
    with pytest.raises(ValueError,match='Distinct ReadMe'): make_plan(a,'documentation',False,True)


def test_commit_hook_failure_rolls_back(tmp_path):
    root=tmp_path/'dataset'; root.mkdir(); report=tmp_path/'report'; report.mkdir()
    (root/'a').write_bytes(b'a'); seen=[]
    def fail(): raise OSError('failed provenance write')
    with pytest.raises(OSError,match='failed provenance'):
        run_transaction(root,tmp_path/'work',[op('a','b',b'a')],lambda:None,report,commit_hook=fail,rollback_hook=lambda:seen.append(True))
    assert seen==[True] and (root/'a').read_bytes()==b'a' and not (root/'b').exists()


def test_pair_sheets_and_compact_report(tmp_path):
    ds=tmp_path/'dataset'; ds.mkdir(); out=tmp_path/'report'; out.mkdir()
    source=ds/'OpenSARShip_1'/'s'/'Patch_Uint8'/'Visual_Cargo_x1_y2.tif'
    jpg=ds/'OpenSARShip_uint8'/'Cargo'/'1_2_3_4_y2.jpg'
    for p in (source,jpg):
        p.parent.mkdir(parents=True,exist_ok=True); Image.new('L',(8,6),128).save(p)
    common=dict(observation_id='s_x1_y2',resolved_polarization='VV',polarization_source='candidate_single_pol_source',file_kind='image',status='review',review_reasons='jpeg_native_content_requires_review')
    rows=[]; srcid='source'
    for p,logical,rep,iid,dest in [(source,'OpenSARShip-1','Patch_Uint8',srcid,'Visual_Cargo_x1_y2_VV.tif'),(jpg,'OpenSARShip-uint8','Standalone_Uint8','jpeg','1_2_3_4_VV.jpg')]:
        rel=p.relative_to(ds).as_posix(); short='/'.join(rel.split('/')[1:]); newrel=str(Path(rel).with_name(dest)).replace('\\','/')
        rows.append({**common,'dataset':logical,'representation':rep,'original_image_id':iid,'original_source_image_id':srcid,'proposed_source_image_id':srcid,
                     'original_relative_path':short,'proposed_relative_path':'/'.join(newrel.split('/')[1:]),'original_filename':p.name,'proposed_filename':dest,
                     'original_dataset_relative_path':rel,'proposed_dataset_relative_path':newrel,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
                     'reasons':'replace_repeated_y_with_verified_single_polarization','content_status':'native_similarity_review' if rep=='Standalone_Uint8' else 'not_applicable'})
    a=pd.DataFrame(rows)
    x=write_proposal_reports(a,out)
    assert x.loc[x.representation.eq('Standalone_Uint8'),'jpeg_integer_3'].item()=='3'
    assert (out/'filename_proposals_uint8_jpegs.csv').is_file()
    assert render_jpeg_review(a,ds,out/'review')==1
    assert len(list((out/'review').glob('*.png')))==2
    assert len(pd.read_csv(out/'review'/'comparison_manifest.csv'))==2
    jpg.write_bytes(b'bad')
    with pytest.raises(ValueError,match='hash mismatch'): render_jpeg_review(a,ds,out/'review2')


def test_recovery_after_interruption(tmp_path):
    from opensarship.filename_transaction import recover_interrupted_transaction
    ds=tmp_path/'dataset'; ds.mkdir(); reports=tmp_path/'report'; reports.mkdir(); work=tmp_path/'work'; work.mkdir()
    ops=[{**op('a_vv.tif','a_VV.tif',b'a'),'staged':'0000000.original'},
         {**op('b_vh.tif','b_VH.tif',b'b'),'staged':'0000001.original'},
         {**op('c_vv.tif','c_VV.tif',b'c'),'staged':'0000002.original'}]
    (work/'0000000.original').write_bytes(b'a'); (ds/'a_VV.tif').write_bytes(b'a')
    (work/'0000001.original').write_bytes(b'b'); (ds/'c_vv.tif').write_bytes(b'c')
    (work/'plan.json').write_text(json.dumps({'dataset':str(ds),'operations':ops}))
    recover_interrupted_transaction(ds,reports,work)
    assert {p.name:p.read_bytes() for p in ds.iterdir()}=={'a_vv.tif':b'a','b_vh.tif':b'b','c_vv.tif':b'c'}
    assert not work.exists()


def test_post_mapping_actual_ids_and_metadata(tmp_path):
    import opensarship.standardization as cli
    from test_filenames import fixture
    from opensarship.filenames import plan_filenames
    before=plan_filenames(*fixture()).astype(object)
    before=before.where(pd.notna(before),'')
    before['original_dataset_relative_path']=[d.replace('-','_')+'/'+r for d,r in zip(before.dataset,before.original_relative_path)]
    before['proposed_dataset_relative_path']=[d.replace('-','_')+'/'+r for d,r in zip(before.dataset,before.proposed_relative_path)]
    plan=[op(r.original_dataset_relative_path,r.proposed_dataset_relative_path,b'example') for r in before.itertuples(index=False) if r.original_relative_path!=r.proposed_relative_path]
    after=before.copy()
    for a,b in [('original_dataset_relative_path','proposed_dataset_relative_path'),('original_relative_path','proposed_relative_path'),('original_image_id','proposed_image_id'),('original_source_image_id','proposed_source_image_id')]: after[a]=after[b]
    expected={r.original_dataset_relative_path:(int(r.size_bytes),r.sha256) for r in after.itertuples(index=False)}
    assert cli.verify_post_mapping(before,after,plan,expected,tmp_path/'mapping.csv.gz')['images_verified']==2
    after.loc[after.representation.eq('Standalone_Uint8'),'original_source_image_id']='wrong'
    with pytest.raises(ValueError,match='source image association'): cli.verify_post_mapping(before,after,plan,expected)
