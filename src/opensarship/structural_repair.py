#!/usr/bin/env python3
"""Conservative image-format and XML repairs; never re-encode image pixels.

Audit first, then apply only unambiguous repairs. Run after successful setup
and before generating research checkpoints. No new dataset annotation fields.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import codecs
import shutil
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
import warnings
import zipfile

from PIL import Image
import tifffile
import numpy as np
from opensarship.xml import parse_xml_bytes
from opensarship.runtime import progress
from opensarship.filename_transaction import expected_file_count
from opensarship.acquisition import (filesystem_root, check_plain, walk_sorted, hash_file,
                               atomic_json, csv_report, write_inventory, safe_parts, log)

IMAGE_EXTS = {'.tif', '.tiff', '.png', '.jpg', '.jpeg'}
SOURCE_DIRS = ('OpenSARShip_1','OpenSARShip_2','OpenSARShip_uint8','OpenSARShip_original_zip')
CANONICAL_EXT = {'TIFF':'.tif','PNG':'.png','JPEG':'.jpg'}
VALID_EXT = {'TIFF':{'.tif','.tiff'},'PNG':{'.png'},'JPEG':{'.jpg','.jpeg'}}
MAX_ARRAY_VALUES = 64_000_000
MAX_IMAGE_BYTES = 256*1024*1024


def digest(raw): return hashlib.sha256(raw).hexdigest()


def signature(raw):
    if raw.startswith((b'II\x2a\x00',b'MM\x00\x2a',b'II\x2b\x00',b'MM\x00\x2b')): return 'TIFF'
    if raw.startswith(b'\x89PNG\r\n\x1a\n'): return 'PNG'
    if raw.startswith(b'\xff\xd8\xff'): return 'JPEG'
    return None


def inspect_image(path):
    """Decode native TIFF arrays and verify/load visual formats without saving."""
    row = {'declared_extension':path.suffix,'actual_format':'','sha256':'','size_bytes':path.stat().st_size,
           'shape':'','dtype':'','frames':'','status':'review','action':'none','error':''}
    try:
        if row['size_bytes'] > MAX_IMAGE_BYTES: raise ValueError('Image exceeds bounded inspection size')
        raw=path.read_bytes(); row['sha256']=digest(raw)
        fmt=signature(raw); row['actual_format']=fmt or 'unknown'
        if fmt is None: raise ValueError('Unrecognized binary signature')
        if fmt=='TIFF':
            with tifffile.TiffFile(io.BytesIO(raw)) as t:
                if not t.series: raise ValueError('TIFF contains no image series')
                if sum(int(np.prod(s.shape,dtype=object)) for s in t.series)>MAX_ARRAY_VALUES:
                    raise ValueError('TIFF decoded array exceeds inspection limit')
                shapes=[]; dtypes=[]
                for series in t.series:
                    a=series.asarray()
                    if not a.size: raise ValueError('Empty TIFF array')
                    shapes.append(list(a.shape)); dtypes.append(str(a.dtype))
                row.update(shape=json.dumps(shapes),dtype=';'.join(dtypes),frames=len(t.pages))
        else:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw)) as im:
                    if im.format!=fmt: raise ValueError('Decoder and binary signature disagree')
                    if im.width*im.height*max(1,len(im.getbands()))*getattr(im,'n_frames',1)>MAX_ARRAY_VALUES:
                        raise ValueError('Image exceeds decoded array inspection limit')
                    im.verify()
                with Image.open(io.BytesIO(raw)) as im:
                    shapes=[]; dtypes=[]
                    for i in range(getattr(im,'n_frames',1)):
                        im.seek(i); im.load(); a=np.asarray(im)
                        shapes.append(list(a.shape)); dtypes.append(str(a.dtype))
                    row.update(shape=json.dumps(shapes),dtype=';'.join(dtypes),frames=len(shapes))
        row['status']='valid'
        if path.suffix.lower() not in VALID_EXT[fmt]: row['action']='rename_extension'
    except Exception as exc:
        row['error']=f'{type(exc).__name__}: {exc}'
    return row


def inspect_xml(raw, allow_lossy=False):
    """Reuse the prior ShipList repair rules; no recovery parser or reserialization."""
    row={'status':'review','action':'none','original_sha256':digest(raw),'repaired_sha256':'',
         'repair_type':'','repair_events_json':'[]','lossy_replacement_count':0,'error':''}
    # No DTD/entity processing in this repair workflow. Preserve original on review.
    # Remove NULs for detection of UTF-16/UTF-32 ASCII tokens, not for parsing.
    if re.search(rb'<!\s*(DOCTYPE|ENTITY)\b',raw.replace(b'\x00',b''),re.I):
        row['error']='DTD/entity declaration requires manual review'; return row,None
    try:
        root,audit=parse_xml_bytes(raw,include_repaired_bytes=True)
    except (ValueError,LookupError,UnicodeError) as exc:
        root=None; audit={'final_error':f'{type(exc).__name__}: {exc}'}
    # A declared Chinese encoding may be perfectly decodable even when Expat
    # does not support it. Recover only an explicit, recognized declaration.
    # Unknown mixed byte fragments remain unresolved; the shared parser has
    # one exact, audited exception for the legacy callsign placeholder.
    transcoded=None; encoding_event=None
    if root is None:
        decl=re.match(rb'\s*<\?xml\s+[^?]*?encoding\s*=\s*([\'\"])([A-Za-z0-9_.-]+)\1[^?]*?\?>',raw,re.I)
        if decl:
            declared=decl.group(2).decode('ascii')
            try:
                codec=codecs.lookup(declared).name
                if codec in {'gb2312','gbk','gb18030','big5','big5hkscs','cp950'}:
                    text=raw.decode(codec,errors='strict')
                    # A strict round trip rules out lossy byte interpretation.
                    if text.encode(codec,errors='strict')!=raw:
                        raise UnicodeError('Declared encoding is not byte-round-trip reversible')
                    # Replace only the encoding declaration, not element values.
                    text=re.sub(r'(<\?xml\s+[^?]*?encoding\s*=\s*)([\'\"])[A-Za-z0-9_.-]+\2',
                                lambda m:m.group(1)+m.group(2)+'UTF-8'+m.group(2),text,count=1,flags=re.I)
                    transcoded=text.encode('utf-8')
                    root,audit=parse_xml_bytes(transcoded,include_repaired_bytes=True)
                    if root is not None:
                        encoding_event={'field':'xml_declaration','repair_counts':{'declared_encoding_transcoded':1},
                                        'original_encoding':declared,'result_encoding':'UTF-8',
                                        'before_sha256':digest(raw),'after_sha256':digest(transcoded),
                                        'lossy_replacement_count':0}
            except (ValueError,LookupError,UnicodeError) as exc:
                root=None; audit={'final_error':f'Declared encoding recovery failed: {exc}'}
    events=json.loads(audit.get('repair_events_json','[]'))
    if encoding_event: events.insert(0,encoding_event)
    repair_type=';'.join(sorted({k for e in events for k in e.get('repair_counts',{})}))
    row.update(repair_type=repair_type,repair_events_json=json.dumps(events,ensure_ascii=True),
               lossy_replacement_count=audit.get('lossy_replacement_count',0),
               error=audit.get('final_error') or audit.get('original_error') or '')
    if root is None: return row,None
    if not audit['xml_repaired'] and encoding_event is None:
        row.update(status='valid',repaired_sha256=row['original_sha256']); return row,None
    candidate=audit.get('repaired_bytes',transcoded); row['repaired_sha256']=digest(candidate)
    if row['lossy_replacement_count'] and not allow_lossy:
        row['error']='Ambiguous or illegal text bytes: explicit --allow-lossy-xml required; original preserved'
        return row,None
    # Independently verify the candidate is UTF-8 and strictly parseable.
    import xml.etree.ElementTree as ET
    try:
        candidate.decode('utf-8', errors='strict')
        ET.fromstring(candidate)
    except (UnicodeError, ET.ParseError) as exc:
        row['error']=f'Candidate strict validation failed: {exc}'
        return row,None
    row.update(status='repairable',action='repair_xml')
    return row,candidate


def path_key(path): return unicodedata.normalize('NFC',path.as_posix()).casefold()


def atomic_bytes(path, raw):
    fd,name=tempfile.mkstemp(prefix='.xml-repair-',dir=path.parent)
    tmp=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--dataset-dir',default='dataset')
    p.add_argument('--reports-dir',default='reports')
    p.add_argument('--audit-only',action='store_true',help='Report proposed repairs without changing dataset')
    p.add_argument('--allow-lossy-xml',action='store_true',help='Permit prior audited U+FFFD substitution in known text fields only')
    args=p.parse_args(argv)
    for value in (args.dataset_dir,args.reports_dir):
        if len(safe_parts(value))!=1: p.error('Expected a single directory name under root')
    if args.dataset_dir.casefold()==args.reports_dir.casefold(): p.error('Dataset and reports must differ')
    return repair_dataset(args.root, dataset_dir=args.dataset_dir, reports_dir=args.reports_dir, audit_only=args.audit_only, allow_lossy_xml=args.allow_lossy_xml)


def repair_dataset(root, *, dataset_dir="dataset", reports_dir="reports", audit_only=False, allow_lossy_xml=False):
    from types import SimpleNamespace
    args=SimpleNamespace(dataset_dir=dataset_dir,reports_dir=reports_dir,audit_only=audit_only,allow_lossy_xml=allow_lossy_xml)
    root=filesystem_root(Path(root)); dataset=root/args.dataset_dir; reports=root/args.reports_dir
    check_plain(dataset); check_plain(reports)
    setup=json.loads((reports/'dataset_inventory_summary.json').read_text(encoding='utf-8'))
    if not setup.get('complete') or not setup.get('all_archive_formats_processed') or setup.get('keep_nested'):
        raise RuntimeError('Run successful complete setup with nested archive cleanup first')
    if not (reports/'extraction_manifest.csv.gz').is_file():
        raise RuntimeError('Missing extraction provenance; use the integrated setup script first')
    selected={Path(n).stem for n in setup['selected_archives']}
    if not selected or not selected.issubset(SOURCE_DIRS): raise ValueError('Unknown setup source selection')
    if {p.name for p in dataset.iterdir()}!=selected: raise ValueError('Dataset does not match setup selected roots')
    if (root/'rename_work').exists(): raise RuntimeError('Unfinished filename transaction; preserve rename_work')
    lock=root/'fix_work'; lock.mkdir(exist_ok=False)
    out=None
    try:
        # One compact audit directory per execution; never overwrite the extraction baseline.
        audit_root=reports/'structural_fixes'; audit_root.mkdir(exist_ok=True); check_plain(audit_root)
        out=Path(tempfile.mkdtemp(prefix='run-',dir=audit_root))
        paths=[]; occupied=defaultdict(list)
        def walk_error(exc): raise exc
        for folder,dirs,files in walk_sorted(dataset,walk_error):
            for name in dirs+files:
                path=folder/name; check_plain(path)
                occupied[path_key(path.relative_to(dataset))].append(path)
            for name in files:
                path=folder/name
                if not path.is_file(): raise ValueError(f'Nonregular file: {path}')
                if path.suffix.lower() in ('.zip','.rar'): raise ValueError(f'Unprocessed archive: {path}')
                paths.append(path)
        if len(paths)!=expected_file_count(setup,reports,dataset):
            raise ValueError('Dataset file count differs from successful setup; investigate before repair')
        images=[]; xmls=[]; candidates={}; renames=[]
        log('Step 1 of 3: Inspect image binary formats and XML syntax')
        for path in progress(paths,desc="Inspecting image and XML files"):
            rel=path.relative_to(dataset).as_posix()
            if path.suffix.lower() in IMAGE_EXTS:
                row=inspect_image(path); row.update(relative_path=rel,new_relative_path=rel)
                images.append(row)
                if row['action']=='rename_extension':
                    dest=path.with_suffix(CANONICAL_EXT[row['actual_format']]); row['new_relative_path']=dest.relative_to(dataset).as_posix()
                    renames.append((path,dest,row))
            elif path.suffix.lower()=='.xml':
                raw=path.read_bytes(); row,candidate=inspect_xml(raw,args.allow_lossy_xml); row['relative_path']=rel; xmls.append(row)
                if candidate is not None: candidates[path]=(raw,candidate,row)
        destinations=Counter(path_key(dest.relative_to(dataset)) for _,dest,_ in renames)
        safe_renames=[]
        for source,dest,row in renames:
            key=path_key(dest.relative_to(dataset))
            if occupied.get(key) or destinations[key]!=1:
                row.update(status='review',action='none',error='Extension correction would collide with another filesystem entry')
            else: safe_renames.append((source,dest,row))
        image_fields=['relative_path','new_relative_path','declared_extension','actual_format','size_bytes','sha256','shape','dtype','frames','status','action','error']
        xml_fields=['relative_path','status','action','original_sha256','repaired_sha256','repair_type','lossy_replacement_count','repair_events_json','error']
        def write_audits():
            with gzip.open(out/'image_audit.csv.gz','wt',encoding='utf-8',newline='') as f:
                w=csv.DictWriter(f,fieldnames=image_fields); w.writeheader(); w.writerows(images)
            csv_report(out/'xml_audit.csv',xml_fields,xmls)
        write_audits()
        log(f'Image candidates: {len(safe_renames):,}; XML repair candidates: {len(candidates):,}')
        log('Step 2 of 3: Apply verified structural repairs' if not args.audit_only else 'Step 2 of 3: Audit only — no dataset changes')
        if not args.audit_only:
            # Preserve all XML originals before any changes; this is outside dataset.
            if candidates:
                with zipfile.ZipFile(out/'xml_originals.zip','x',compression=zipfile.ZIP_DEFLATED) as z:
                    for path,(raw,_,_) in candidates.items(): z.writestr(path.relative_to(dataset).as_posix(),raw)
            # Durable per-operation journal permits diagnosis after interruption.
            with (out/'applied_repairs.csv').open('x',encoding='utf-8',newline='') as f:
                w=csv.writer(f); w.writerow(['operation','original_path','result_path','before_sha256','after_sha256']); f.flush(); os.fsync(f.fileno())
                for source,dest,row in progress(safe_renames,desc="Correcting image extensions"):
                    if dest.exists() or dest.is_symlink() or hash_file(source)!=row['sha256']:
                        raise IOError(f'Source changed or destination exists: {source}')
                    # Exclusive hard link avoids POSIX rename overwriting a competing file.
                    # For unsupported filesystems use an exclusive byte-preserving copy.
                    try:
                        os.link(source,dest)
                    except OSError:
                        # FAT/exFAT and some network mounts do not support hard links.
                        # Use exclusive creation; never overwrite an existing target.
                        created=False
                        try:
                            with source.open('rb') as inp, dest.open('xb') as fout:
                                created=True
                                shutil.copyfileobj(inp,fout)
                                fout.flush(); os.fsync(fout.fileno())
                        except BaseException:
                            if created: dest.unlink(missing_ok=True)
                            raise
                    try:
                        if hash_file(dest)!=row['sha256']: raise IOError(f'Image checksum mismatch: {dest}')
                        source.unlink()
                    except BaseException:
                        dest.unlink(missing_ok=True); raise
                    row['status']='renamed'; w.writerow(['extension',row['relative_path'],row['new_relative_path'],row['sha256'],row['sha256']]); f.flush(); os.fsync(f.fileno())
                for path,(raw,candidate,row) in progress(candidates.items(),desc="Repairing XML"):
                    if path.read_bytes()!=raw: raise IOError(f'XML changed since inspection: {path}')
                    atomic_bytes(path,candidate)
                    if hash_file(path)!=row['repaired_sha256']: raise IOError(f'XML checksum mismatch: {path}')
                    row['status']='repaired'; w.writerow(['xml',row['relative_path'],row['relative_path'],row['original_sha256'],row['repaired_sha256']]); f.flush(); os.fsync(f.fileno())
        log('Step 3 of 3: Write repair audits and post-repair inventory')
        write_audits()
        inventory=write_inventory(dataset,out)
        if inventory['inventory_errors'] or inventory['counts'].get('file')!=len(paths): raise IOError('Post-repair inventory changed file population or contains errors')
        unresolved=sum(r['status']=='review' for r in images+xmls)
        summary={'complete':True,'audit_only':args.audit_only,'allow_lossy_xml':args.allow_lossy_xml,
                 'images_inspected':len(images),'xml_inspected':len(xmls),'image_status':dict(Counter(r['status'] for r in images)),
                 'xml_status':dict(Counter(r['status'] for r in xmls)),'image_formats':dict(Counter(r['actual_format'] for r in images)),
                 'unresolved':unresolved,'file_count_unchanged':True,'inventory':inventory}
        atomic_json(out/'fix_summary.json',summary)
        log(f'Images inspected: {len(images):,}; XML files inspected: {len(xmls):,}; unresolved: {unresolved:,}')
        log(f'Reports: {out}')
        if unresolved: log('WARNING — unresolved defects preserved for review; see audit tables')
        return 2 if unresolved else 0
    except BaseException as exc:
        if out is not None: atomic_json(out/'fix_summary.json',{'complete':False,'error':str(exc),'note':'Some individually verified repairs may already have been applied; see applied_repairs.csv and XML backup.'})
        raise
    finally:
        lock.rmdir()


if __name__=='__main__': sys.exit(main())
