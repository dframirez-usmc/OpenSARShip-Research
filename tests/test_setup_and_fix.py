import csv, gzip, hashlib, io, json, struct, sys, zipfile, zlib
from pathlib import Path
from unittest.mock import Mock
import pytest
from PIL import Image
import numpy as np
import tifffile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import opensarship.acquisition as setup
import opensarship.structural_repair as fix

SCENE='S1A_IW_SLC__1SDV_20150914T102506_20150914T102536_007710_00AB4B_29F8'

def zip_bytes(items):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for k,v in items: z.writestr(k,v)
    return buf.getvalue()

def rar_bytes(items):
    # Genuine RAR4 stored-file fixture; compressed backend is tested separately.
    def hdr(t,flags,payload):
        body=struct.pack('<BHH',t,flags,7+len(payload))+payload
        return struct.pack('<H',zlib.crc32(body)&0xffff)+body
    data=b'Rar!\x1a\x07\x00'+hdr(0x73,0,b'\0'*6)
    for name,contents in items:
        name=name.encode('ascii')
        payload=struct.pack('<IIBIIBBHI',len(contents),len(contents),2,zlib.crc32(contents)&0xffffffff,0x50210000,20,0x30,len(name),0x20)+name
        data+=hdr(0x74,0x8000,payload)+contents
    return data+hdr(0x7b,0,b'')

def put(root,key,items):
    d=root/'downloads'; d.mkdir(exist_ok=True)
    (d/setup.SOURCE_NAMES[key]).write_bytes(zip_bytes(items))

def run(root,*args): return setup.main(['--root',str(root),'--offline',*args])
def summary(root): return json.loads((root/'reports/dataset_inventory_summary.json').read_text())

def mock_rar(monkeypatch):
    import rarfile
    monkeypatch.setattr(setup,'check_sevenzip',lambda *a:'fake-7z')
    monkeypatch.setattr(rarfile,'tool_setup',lambda **k:None)


def test_default_layout_rar_and_provenance(tmp_path,monkeypatch):
    mock_rar(monkeypatch)
    put(tmp_path,'1',[(SCENE+'(1).zip',zip_bytes([(SCENE+'/Patch RGB/A B.tif',b'test')]))])
    put(tmp_path,'2',[('OpenSARShip2/'+SCENE+'.rar',rar_bytes([(SCENE+'/Patch/a.tif',b'RAR data')]))])
    put(tmp_path,'uint8',[('OpenSARShip/Search and Rescue vessel/sample.jpg',b'jpeg')])
    assert run(tmp_path,'--verify-existing')==0
    d=tmp_path/'dataset'
    assert (d/'OpenSARShip_1'/SCENE/'Patch_RGB/A B.tif').read_bytes()==b'test'
    assert (d/'OpenSARShip_2'/SCENE/'Patch/a.tif').read_bytes()==b'RAR data'
    assert (d/'OpenSARShip_uint8/Search_And_Rescue_Vessel/sample.jpg').is_file()
    assert not list(d.rglob('*.zip')) and not list(d.rglob('*.rar'))
    assert not (d/'OpenSARShip_original_zip').exists()
    assert summary(tmp_path)['counts']['file']==3
    assert summary(tmp_path)['nested_rar_count']==1
    with gzip.open(tmp_path/'reports/extraction_manifest.csv.gz','rt',encoding='utf-8') as f:
        rows=list(csv.DictReader(f)); assert sum(r['retained']=='True' for r in rows)==3
        assert all('setup_work' not in r['relative_path'] for r in rows)
    assert not (tmp_path/'setup_work').exists()
    assert len(list((tmp_path/'downloads').glob('*.zip')))==3
    with pytest.raises(FileExistsError): run(tmp_path)
    assert (d/'OpenSARShip_2'/SCENE/'Patch/a.tif').exists()

@pytest.mark.parametrize('bad',[b'not a zip',zip_bytes([('../escape',b'x')]),zip_bytes([('A B/a',b'a'),('A_B/b',b'b')])])
def test_all_or_nothing_second_source_failure(tmp_path,monkeypatch,bad):
    mock_rar(monkeypatch)
    put(tmp_path,'1',[('ok.zip',zip_bytes([('ok/Patch/a',b'good')]))])
    put(tmp_path,'2',[('OpenSARShip2/bad.zip',bad)])
    with pytest.raises(Exception): run(tmp_path,'--sources','1','2')
    assert not (tmp_path/'dataset').exists()
    assert not (tmp_path/'setup_work').exists()
    assert not (tmp_path/'reports/dataset_inventory_summary.json').exists()
    assert not json.loads((tmp_path/'reports/setup_failure.json').read_text())['complete']
    assert len(list((tmp_path/'downloads').glob('*.zip')))==2


def test_rar_failure_rolls_back_earlier_zip(tmp_path,monkeypatch):
    mock_rar(monkeypatch)
    put(tmp_path,'1',[('ok.zip',zip_bytes([('ok/a',b'good')]))])
    put(tmp_path,'2',[('broken.rar',b'bad')])
    with pytest.raises(Exception): run(tmp_path,'--sources','1','2')
    assert not (tmp_path/'dataset').exists() and not (tmp_path/'setup_work').exists()


def test_dependency_preflight(tmp_path,monkeypatch):
    monkeypatch.setattr(setup.shutil,'which',lambda *a:None)
    monkeypatch.setattr(setup,'sevenzip_install_candidates',lambda:[])
    with pytest.raises(RuntimeError,match='7-Zip'): run(tmp_path,'--sources','2')
    assert not (tmp_path/'dataset').exists()
    put(tmp_path,'1',[('x',b'x')]); assert run(tmp_path,'--sources','1')==0


def test_dependency_probe(monkeypatch,tmp_path):
    import rarfile
    exe=tmp_path/'7zz'; exe.touch()
    monkeypatch.setenv('PATH','')
    monkeypatch.setattr(setup,'sevenzip_install_candidates',lambda:[])
    monkeypatch.setattr(setup.shutil,'which',lambda n:str(exe) if n=='7zz' else None)
    monkeypatch.setattr(setup.subprocess,'run',lambda *a,**k:Mock(returncode=0,stdout='  CK Rar rar  Rar!'))
    monkeypatch.setattr(rarfile,'tool_setup',lambda **k:None)
    assert setup.check_sevenzip()==str(exe.resolve())
    monkeypatch.setattr(setup.subprocess,'run',lambda *a,**k:Mock(returncode=0,stdout='ZIP only'))
    with pytest.raises(RuntimeError,match='RAR support'): setup.check_sevenzip()


def test_publication_failure_rollback(tmp_path,monkeypatch):
    put(tmp_path,'1',[('a',b'a')]); (tmp_path/'dataset').mkdir()
    def fail(*a): raise PermissionError('injected directory publication failure')
    monkeypatch.setattr(setup,'publish_directory',fail)
    with pytest.raises(PermissionError): run(tmp_path,'--sources','1')
    assert not (tmp_path/'dataset').exists() and not (tmp_path/'setup_work').exists()
    assert not (tmp_path/'reports/dataset_inventory_summary.json').exists()


def test_checksum_only_and_missing_download(tmp_path):
    put(tmp_path,'1',[('a',b'a')]); assert run(tmp_path,'--sources','1','--checksum-only')==0
    assert not (tmp_path/'dataset').exists()
    with pytest.raises(FileNotFoundError): run(tmp_path,'--sources','1','uint8')
    assert not (tmp_path/'dataset').exists()


def test_nested_recursion_and_windows_path():
    assert setup.windows_extended_path(r'D:\test\x')==r'\\?\D:\test\x'


def png_bytes():
    buf=io.BytesIO(); Image.fromarray(np.arange(16,dtype=np.uint8).reshape(4,4)).save(buf,format='PNG'); return buf.getvalue()
def tiff_bytes():
    buf=io.BytesIO(); tifffile.imwrite(buf,np.arange(16,dtype=np.float32).reshape(4,4)); return buf.getvalue()


def test_fix_preserves_image_bytes_and_xml_originals(tmp_path):
    png,tiff=png_bytes(),tiff_bytes()
    xml=b'<ShipList>\n<ship>\n<Name>A & B</Name>\n</ship>\n<\\ShipList>'
    valid='<ShipList><ship><Name>中文</Name></ship></ShipList>'.encode()
    put(tmp_path,'1',[(SCENE+'.zip',zip_bytes([(SCENE+'/Patch/Cargo_x1_y2_vv.tif',png),(SCENE+'/Patch/Cargo_x3_y4_vh.png',tiff),(SCENE+'/Ship.xml',xml),(SCENE+'/Metadata.xml',valid)]))])
    assert run(tmp_path,'--sources','1')==0
    base=tmp_path/'dataset/OpenSARShip_1'/SCENE
    assert fix.main(['--root',str(tmp_path),'--audit-only'])==0
    assert (base/'Patch/Cargo_x1_y2_vv.tif').exists() and (base/'Ship.xml').read_bytes()==xml
    assert fix.main(['--root',str(tmp_path)])==0
    assert (base/'Patch/Cargo_x1_y2_vv.png').read_bytes()==png
    assert (base/'Patch/Cargo_x3_y4_vh.tif').read_bytes()==tiff
    assert (base/'Metadata.xml').read_bytes()==valid
    assert b'A &amp; B' in (base/'Ship.xml').read_bytes()
    backup=next((tmp_path/'reports/structural_fixes').rglob('xml_originals.zip'))
    with zipfile.ZipFile(backup) as z: assert z.read('OpenSARShip_1/'+SCENE+'/Ship.xml')==xml
    assert fix.main(['--root',str(tmp_path)])==0


def test_fix_collision_and_corruption_preserved(tmp_path):
    png=png_bytes(); bad=b'broken'
    put(tmp_path,'1',[('Patch/a.tif',png),('Patch/a.png',png),('Patch/b.tif',bad),('Ship.xml',b'<ShipList><ship></ShipList>')])
    assert run(tmp_path,'--sources','1')==0
    assert fix.main(['--root',str(tmp_path)])==2
    d=tmp_path/'dataset/OpenSARShip_1/Patch'
    assert (d/'a.tif').read_bytes()==png and (d/'a.png').read_bytes()==png and (d/'b.tif').read_bytes()==bad


def test_xml_lossy_requires_explicit_permission():
    raw=b'<ShipList>\n<ship>\n<Name>A\xffB</Name>\n</ship>\n</ShipList>'
    row,candidate=fix.inspect_xml(raw); assert row['status']=='review' and candidate is None
    row,candidate=fix.inspect_xml(raw,True); assert row['status']=='repairable' and b'\xef\xbf\xbd' in candidate
    row,candidate=fix.inspect_xml(b'<ShipList>\n<ship>\n<Length>1\x012</Length>\n</ship>\n</ShipList>',True)
    assert row['status']=='review' and candidate is None


def test_normalized_source_paths(tmp_path):
    from opensarship import RunConfig
    for n in ('OpenSARShip_1','OpenSARShip_2','OpenSARShip_uint8'): (tmp_path/n).mkdir()
    cfg=RunConfig(tmp_path,tmp_path/'outputs'); cfg.verify_sources()
    assert cfg.dataset_paths['OpenSARShip-1']==tmp_path/'OpenSARShip_1'


def test_xml_declared_chinese_encoding_preserved():
    # Explicit, strictly reversible GB18030 is safe to transcode; no translation.
    raw='<?xml version="1.0" encoding="GB18030"?>\n<ShipList><ship><Name>中文船</Name></ship></ShipList>'.encode('gb18030')
    row,candidate=fix.inspect_xml(raw)
    assert row['status']=='repairable' and row['lossy_replacement_count']==0
    assert b'encoding="UTF-8"' in candidate
    assert '中文船' in candidate.decode('utf-8')
    assert row['repair_type']=='declared_encoding_transcoded'


@pytest.mark.parametrize('already_on_path',[False,True])
def test_standard_install_fallback_and_process_path(tmp_path, monkeypatch, already_on_path):
    import rarfile, os
    exe=tmp_path/'Program Files'/'7-Zip'/'7z.exe'
    exe.parent.mkdir(parents=True); exe.touch()
    monkeypatch.setenv('PATH',str(exe.parent) if already_on_path else '')
    monkeypatch.setattr(setup.shutil,'which',lambda *a:None)
    monkeypatch.setattr(setup,'sevenzip_install_candidates',lambda:[tmp_path/'missing',exe])
    probe=Mock(return_value=Mock(returncode=0,stdout='  CK Rar rar Rar!'))
    backend=Mock()
    monkeypatch.setattr(setup.subprocess,'run',probe)
    monkeypatch.setattr(rarfile,'tool_setup',backend)
    monkeypatch.setattr(rarfile,'SEVENZIP_TOOL',rarfile.SEVENZIP_TOOL)
    assert setup.check_sevenzip()==str(exe.resolve())
    assert os.environ['PATH']==str(exe.parent)
    assert probe.call_args.args[0]==[str(exe.resolve()),'i']
    assert rarfile.SEVENZIP_TOOL==str(exe.resolve())
    backend.assert_called_once()


def test_explicit_override_failure_does_not_fallback(tmp_path,monkeypatch):
    fallback=Mock(return_value=[])
    monkeypatch.setattr(setup,'sevenzip_install_candidates',fallback)
    with pytest.raises(RuntimeError,match='executable not found'):
        setup.check_sevenzip(str(tmp_path/'missing.exe'))
    fallback.assert_not_called()


def test_invalid_path_candidate_falls_back(tmp_path,monkeypatch):
    import rarfile, os
    bad=tmp_path/'bad'/'7z'; good=tmp_path/'good'/'7z'
    for p in (bad,good): p.parent.mkdir(); p.touch()
    monkeypatch.setenv('PATH',str(bad.parent))
    monkeypatch.setattr(setup.shutil,'which',lambda name:str(bad) if name=='7z' else None)
    monkeypatch.setattr(setup,'sevenzip_install_candidates',lambda:[good])
    monkeypatch.setattr(setup.subprocess,'run',Mock(side_effect=[Mock(returncode=0,stdout='ZIP only'),Mock(returncode=0,stdout='  CK Rar rar Rar!')]))
    monkeypatch.setattr(rarfile,'tool_setup',Mock())
    monkeypatch.setattr(rarfile,'SEVENZIP_TOOL',rarfile.SEVENZIP_TOOL)
    assert setup.check_sevenzip()==str(good.resolve())
    assert os.environ['PATH']==str(good.parent)+os.pathsep+str(bad.parent)


def test_bugfix_lossless_callsign_default_and_idempotent():
    raw=b'<ShipList>\n<ship>\n<Callsign>\xa3\xad \xa3\xad</Callsign>\n</ship>\n</ShipList>'
    row,candidate=fix.inspect_xml(raw)
    assert row['status']=='repairable' and row['lossy_replacement_count']==0
    assert candidate==raw.replace(b'\xa3\xad \xa3\xad','－ －'.encode())
    assert fix.inspect_xml(candidate)[0]['status']=='valid'
    assert fix.inspect_xml(candidate)[1] is None
    assert fix.inspect_xml(raw.replace(b'Callsign',b'Name'))[0]['status']=='review'


@pytest.mark.parametrize('answer,expected',[('yes',True),('Y',True),('n',False),('',False),('anything',False)])
def test_download_confirmation(monkeypatch,answer,expected):
    monkeypatch.setattr('builtins.input',lambda prompt:answer)
    assert setup.confirm_download(['OpenSARShip_1.zip']) is expected


def test_download_confirmation_blocks_network(tmp_path,monkeypatch):
    monkeypatch.setattr('builtins.input',lambda prompt:'no')
    fetch=Mock(side_effect=AssertionError('No network on declined download'))
    monkeypatch.setattr(setup,'download',fetch)
    assert setup.main(['--root',str(tmp_path),'--sources','1'])==1
    fetch.assert_not_called()
    assert not (tmp_path/'dataset').exists()
    assert not (tmp_path/'reports'/'download_checksums.csv').exists()
    assert setup.confirm_download([],assume_yes=False)
    assert setup.confirm_download(['x.zip'],assume_yes=True)
