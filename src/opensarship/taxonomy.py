"""Versioned, source-preserving vessel taxonomy enrichment (not ground truth)."""
from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json
import re
import tempfile
import pandas as pd
from .runtime import progress
from .pipeline import load_tables, sha256_file
from . import acquisition as acq

POLICY_PATH = 'docs/taxonomy/vessel_taxonomy_v1.json'
SCHEMA = 'opensarship-vessel-labels-v1'
RAW_AIS = 'raw_AISShipInformation__Ship_Type'
RAW_MT = 'raw_MarineTrafficInformation__Elaborated_type'


def scalar(value):
    """Return JSON null for pandas missing values; preserve source strings verbatim."""
    return None if pd.isna(value) else value.item() if hasattr(value, 'item') else value


def json_digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()


def load_taxonomy(root):
    p = Path(root)/POLICY_PATH
    policy = json.loads(p.read_text(encoding='utf-8'))
    if policy['schema'] != 'opensarship-vessel-taxonomy-v1':
        raise ValueError('Unsupported vessel taxonomy schema')
    if not re.fullmatch(r'\d+\.\d+\.\d+', policy['taxonomy_version']):
        raise ValueError('Invalid taxonomy version')
    for source, mappings in policy['mappings'].items():
        for label, entry in mappings.items():
            path = entry['path']
            for i in range(len(path)):
                key = '/'.join(path[:i+1])
                if key not in policy['nodes'] or policy['nodes'][key]['parent'] != ('/'.join(path[:i]) or None):
                    raise ValueError(f'Invalid taxonomy path for {source}: {label}')
            if any(c not in policy['nodes'] or policy['nodes'][c]['parent'] is not None for c in entry.get('candidate_families',[])):
                raise ValueError(f'Invalid candidate families: {label}')
    if set(policy['ais_code_to_label']) != {str(i) for i in range(100)} or not set(policy['ais_code_to_label'].values()) <= set(policy['mappings']['ais']):
        raise ValueError('Invalid AIS code lookup')
    return policy


def map_label(policy, source, label):
    label = scalar(label)
    if label is None or label == '':
        return dict(label=label, path=[], object_kind='unknown', form=None, status='missing')
    entry = policy['mappings'][source].get(label)
    if entry is None:
        return dict(label=label, path=[], object_kind='unknown', form=None, status='unmapped_review')
    return dict(label=label, **entry)


def resolve(ais, mt, annotations=(), *, ais_code_mismatch=False):
    """Conservative family consensus; detailed path remains a reported candidate.

    Filename and JPEG labels are never independent votes. Form is orthogonal to
    function. Unmapped and conflicting metadata do not become ground truth.
    """
    ap, mp = ais['path'], mt['path']
    af, mf = (ap or [None])[0], (mp or [None])[0]
    reasons = []
    for name, e in [('ais',ais),('marinetraffic',mt)]:
        if e['status'] in ('missing','ambiguous','unmapped_review'):
            reasons.append(name+'_'+e['status'])
    forms = {e['form'] for e in (ais, mt) if e.get('form')}
    form = next(iter(forms)) if len(forms)==1 else None
    if len(forms)>1: reasons.append('reported_form_conflict')
    path = []; family_status = 'unresolved'; detail_source = None
    object_kind = 'unknown'
    conflict = bool(af and mf and af!=mf)
    if af and mt.get('candidate_families') and af not in mt['candidate_families']:
        conflict = True
    if mf and ais.get('candidate_families') and mf not in ais['candidate_families']:
        conflict = True
    non_ship = mt['status']=='non_ship_reported'
    if non_ship and (af or ais['form']): conflict = True
    if ais_code_mismatch:
        reasons.append('ais_code_label_inconsistent')
    if conflict:
        reasons.append('reported_family_or_object_conflict')
    if conflict or ais_code_mismatch:
        family_status='conflict_review'
    elif non_ship:
        family_status='non_ship_reported'; object_kind=mt['object_kind']
        reasons.append('reported_non_ship_not_ground_truth')
    elif 'unmapped_review' in (ais['status'],mt['status']):
        family_status='unmapped_review'
    elif af and mf:
        family_status='metadata_family_agreement'; path=list(mp)
        detail_source='marinetraffic' if len(path)>1 else None
        object_kind='vessel_reported'
    elif af:
        family_status='ais_family_only'; path=list(ap); object_kind='vessel_reported'
    elif mf:
        family_status='marinetraffic_family_only'; path=list(mp); object_kind='vessel_reported'
        detail_source='marinetraffic' if len(path)>1 else None
    elif form:
        family_status='form_only'; object_kind='vessel_reported'
    # Do not assign a specific vessel subtype just because an AIS service role
    # and a MarineTraffic subtype are in the same broader family.
    if len(path)>1:
        reasons.append('detail_is_marinetraffic_reported_not_independently_verified')
    annotation_paths = {e['path'][0] for e in annotations if e['path']}
    if path and annotation_paths - {path[0]}:
        reasons.append('source_annotation_family_disagreement')
    if len(annotation_paths)>1:
        reasons.append('source_annotation_family_variation')
    if any(e['status']=='unmapped_review' for e in annotations):
        reasons.append('unmapped_source_annotation')
    # Keep annotation disagreement visible; do not silently turn annotations into
    # ground truth or discard a metadata-supported candidate.
    return {'family_id':path[0] if path else None,
            'type_id':'/'.join(path[:2]) if len(path)>1 else None,
            'subtype_id':'/'.join(path) if len(path)>2 else None,
            'hierarchy_path':path,'family_status':family_status,
            'detail_source':detail_source,'object_kind':object_kind,
            'reported_form':form,'form_status':'conflict_review' if len(forms)>1 else 'reported' if form else 'unavailable',
            'review_reasons':sorted(set(reasons)),
            'ground_truth_verified':False}


def build_records(policy, observations, images):
    """Produce one enriched record per product-specific observation.

    Image evidence is grouped by representation and original source label, with
    every image ID retained. Source XML raw values are never rewritten.
    """
    oc=['observation_id','scene_id','xml_record_id','dataset','canonical_observation_id',
        'vessel_candidate_group_id','ais_ship_type_code','ais_ship_type_group',
        'mt_elaborated_type','patch_filename_ship_type',RAW_AIS,RAW_MT]
    ic=['observation_id','image_id','image_representation','filename_ship_type']
    O=observations[oc]; I=images[ic]
    if O.observation_id.isna().any() or not O.observation_id.is_unique or I.image_id.isna().any() or not I.image_id.is_unique or set(O.observation_id)!=set(I.observation_id):
        raise ValueError('Taxonomy observation/image association coverage mismatch')
    evidence=defaultdict(list)
    # dropna=False preserves missing source annotations explicitly.
    for (oid,rep,label),g in I.groupby(['observation_id','image_representation','filename_ship_type'],dropna=False,sort=False,observed=True):
        source='jpeg_directory' if rep=='Standalone_Uint8' else 'filename'
        mapped=map_label(policy,source,label)
        evidence[oid].append({'source':source,'representation':scalar(rep),**mapped,
                              'image_ids':sorted(str(x) for x in g.image_id)})
    records=[]
    for row in progress(O.sort_values('observation_id').to_dict('records'),total=len(O),desc='Harmonize vessel taxonomy'):
        r={k:scalar(v) for k,v in row.items()}
        oid=r['observation_id']; code=r['ais_ship_type_code']
        if code is not None:
            if isinstance(code,bool) or int(code)!=code or not 0<=int(code)<=99:
                raise ValueError(f'Unexpected normalized AIS code: {code}')
            code=int(code)
        ais=map_label(policy,'ais',r['ais_ship_type_group']); mt=map_label(policy,'marinetraffic',r['mt_elaborated_type'])
        expected=policy['ais_code_to_label'].get(str(code)) if code is not None else None
        mismatch=(expected!=r['ais_ship_type_group'])
        # The normalized code is an independent check on the label lookup, not
        # an additional vote. Preserve the raw XML text and original code.
        qualifier = code % 10 if code is not None and (20<=code<=29 or 40<=code<=49 or 60<=code<=99) else None
        ais.update(raw_xml=r[RAW_AIS],code=code,expected_label_from_code=expected,
                   reporting_qualifier_digit=qualifier,flag_large_tow_code=(code==32) if code is not None else None)
        mt.update(raw_xml=r[RAW_MT],provider_id=None)
        annotations=sorted(evidence[oid],key=lambda x:(x['representation'],x['label'] or ''))
        result=resolve(ais,mt,annotations,ais_code_mismatch=mismatch)
        records.append({'observation_id':oid,'scene_id':r['scene_id'],'xml_record_id':r['xml_record_id'],
                        'dataset':r['dataset'],'canonical_observation_id':r['canonical_observation_id'],
                        'vessel_candidate_group_id':r['vessel_candidate_group_id'],
                        'source_labels':{'ais':ais,'marinetraffic':mt,'patch_filename_label':r['patch_filename_ship_type'],
                                         'image_annotations':annotations},'harmonized':result})
    if sum(len(a['image_ids']) for r in records for a in r['source_labels']['image_annotations'])!=len(I):
        raise ValueError('Taxonomy image coverage not conserved')
    return records


def summarize(records, policy):
    families=Counter(r['harmonized']['family_id'] or 'unresolved' for r in records)
    types=Counter(r['harmonized']['type_id'] or 'unresolved' for r in records)
    subtypes=Counter(r['harmonized']['subtype_id'] or 'unresolved' for r in records)
    status=Counter(r['harmonized']['family_status'] for r in records)
    reason=Counter(x for r in records for x in r['harmonized']['review_reasons'])
    forms=Counter(r['harmonized']['reported_form'] or 'unavailable' for r in records)
    label_support=Counter(); pairs=Counter(); reviews=[]
    for r in records:
        s=r['source_labels']; h=r['harmonized']; a=s['ais']; m=s['marinetraffic']
        for source,e in [('ais',a),('marinetraffic',m)]:
            label_support[(source,e['label'],e['status'])]+=1
        for source,label,st in {(x['source'],x['label'],x['status']) for x in s['image_annotations']}:
            label_support[(source,label,st)]+=1
        pairs[(a['label'],m['label'],h['family_id'],h['family_status'])]+=1
        if h['family_status'] in ('conflict_review','non_ship_reported','unmapped_review','unresolved','form_only') or any(x.startswith(('source_annotation','unmapped_source','reported_form_conflict')) for x in h['review_reasons']):
            reviews.append({'observation_id':r['observation_id'],'scene_id':r['scene_id'],'ais_code':a['code'],
                            'ais_label':a['label'],'mt_label':m['label'],'ais_candidate':a['path'],
                            'mt_candidate':m['path'],'filename_labels':sorted({x['label'] for x in s['image_annotations'] if x['label'] is not None}),
                            **h})
    crosswalk=[{'source':k[0],'label':k[1],'mapping_status':k[2],'observations':v,
                'candidate_path':map_label(policy,k[0],k[1])['path']} for k,v in sorted(label_support.items(),key=lambda kv:tuple(str(x) for x in kv[0]))]
    pair_rows=[{'ais_label':k[0],'mt_label':k[1],'family_id':k[2],'status':k[3],'observations':v} for k,v in sorted(pairs.items(),key=lambda kv:tuple(str(x) for x in kv[0]))]
    summary={'schema':SCHEMA,'taxonomy_version':policy['taxonomy_version'],'observations':len(records),
             'images':sum(len(x['image_ids']) for r in records for x in r['source_labels']['image_annotations']),
             'products':len({r['scene_id'] for r in records}),'family_counts':dict(sorted(families.items())),
             'type_counts':dict(sorted(types.items())),'subtype_counts':dict(sorted(subtypes.items())),
             'status_counts':dict(sorted(status.items())),'form_counts':dict(sorted(forms.items())),
             'review_reason_counts':dict(sorted(reason.items())),'review_records':len(reviews),
             'ground_truth_verified':False,'source_label_support_units':'observations (one count per distinct source label per observation)'}
    return summary,crosswalk,pair_rows,reviews


def _json(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


def _tree_hashes(root):
    result={}
    for p in root.rglob('*'):
        acq.check_plain(p)
        if p.is_file(): result[p.relative_to(root).as_posix()]=sha256_file(p)
        elif not p.is_dir(): raise ValueError(f'Special file in label output: {p}')
    return result


def write_labels(root, records, policy, provenance):
    """Publish immutable versioned JSON product; repeat is byte-identical or fails.

    Existing output and user-added files are never overwritten or deleted.
    """
    root=Path(root).resolve()
    parent=root
    for name in ('enhancements','metadata','vessel_taxonomy'):
        parent=parent/name; parent.mkdir(exist_ok=True); acq.check_plain(parent)
    final=parent/('v'+policy['taxonomy_version'])
    lock=parent/'.write_lock'; lock.mkdir()
    stage=None
    try:
        stage=Path(tempfile.mkdtemp(prefix='.stage-',dir=parent))
        summary,crosswalk,pairs,reviews=summarize(records,policy)
        groups=defaultdict(list)
        for r in records:
            scene=r['scene_id']
            if not re.fullmatch(r'[A-Za-z0-9_-]+',scene): raise ValueError('Unsafe scene ID')
            groups[scene].append(r)
        for scene,rows in progress(sorted(groups.items()),total=len(groups),desc='Write per-product taxonomy JSON'):
            _json(stage/'products'/f'{scene}.json',{'schema':SCHEMA,'taxonomy_version':policy['taxonomy_version'],
                                                    'scene_id':scene,'observations':sorted(rows,key=lambda r:r['observation_id'])})
        _json(stage/'summary.json',summary); _json(stage/'source_crosswalk.json',crosswalk)
        _json(stage/'ais_mt_crosswalk.json',pairs); _json(stage/'review.json',reviews)
        _json(stage/'taxonomy.json',policy)
        _json(stage/'manifest.json',{'schema':SCHEMA,'taxonomy_version':policy['taxonomy_version'],
                                    'provenance':provenance,'files':_tree_hashes(stage),
                                    'observations':summary['observations'],'images':summary['images']})
        if final.exists() or final.is_symlink():
            acq.check_plain(final)
            if not final.is_dir() or _tree_hashes(final)!=_tree_hashes(stage):
                raise FileExistsError(f'Existing label product differs: {final}; preserve it and review before creating a new taxonomy version')
            print(f'Existing taxonomy labels verified: {final}')
        else:
            acq.publish_directory(stage,final); stage=None
            print(f'Taxonomy labels published: {final}')
        return final,summary
    finally:
        if stage is not None: acq.cleanup_owned(stage)
        lock.rmdir()


def generate_vessel_taxonomy(root, *, assume_yes=False, offline=False, sevenzip=None):
    """Verify/prepare canonical data, then export supplementary taxonomy JSON."""
    from .preparation import require_finalized_dataset, REFERENCE
    root=Path(root).resolve(); policy=load_taxonomy(root)
    cfg=require_finalized_dataset(root,assume_yes=assume_yes,offline=offline,sevenzip=sevenzip)
    tables=load_tables(cfg,7,['df_compiled','df_compiled_images'])
    records=build_records(policy,tables['df_compiled'],tables['df_compiled_images'])
    ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'))
    if len(records)!=ref['counts']['observations'] or len(tables['df_compiled_images'])!=ref['counts']['images']:
        raise ValueError('Taxonomy source population differs from approved reference')
    # Portable provenance: use approved scientific digests rather than compressed
    # checkpoint timestamps or absolute local paths. The generated file manifest
    # also covers the raw source labels, which are not all in the approved digest.
    provenance={'reference_schema':ref['schema'],'reference_sha256':json_digest(ref),
                'source_fingerprints':{k:ref[k]['sha256'] for k in ('file_inventory','image_associations','observation_groups','research_eligibility')},
                'taxonomy_policy_sha256':json_digest(policy),
                'generator_sha256':hashlib.sha256(Path(__file__).read_text(encoding='utf-8').encode('utf-8')).hexdigest()}
    return write_labels(root,records,policy,provenance)


def load_vessel_taxonomy_labels(root, *, version='0.1.0'):
    """Load verified published labels as one row per observation, for explicit joins.

    No changes to the benchmark, canonical catalog or user annotations. The
    generated file manifest detects changes; the approved source-reference
    fingerprint must still match. Source records remain nested Python objects.
    """
    from .preparation import REFERENCE
    if not re.fullmatch(r'\d+\.\d+\.\d+',version): raise ValueError('Invalid taxonomy version')
    root=Path(root).resolve()
    directory=root
    for part in ('enhancements','metadata','vessel_taxonomy','v'+version):
        directory=directory/part; acq.check_plain(directory)
        if not directory.is_dir(): raise FileNotFoundError(directory)
    manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
    if manifest['schema']!=SCHEMA or manifest['taxonomy_version']!=version:
        raise ValueError('Taxonomy label schema/version mismatch')
    actual=_tree_hashes(directory); actual.pop('manifest.json')
    if actual!=manifest['files']:
        raise ValueError('Published taxonomy file manifest differs')
    ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'))
    expected={k:ref[k]['sha256'] for k in ('file_inventory','image_associations','observation_groups','research_eligibility')}
    if manifest['provenance']['source_fingerprints']!=expected or manifest['provenance']['reference_sha256']!=json_digest(ref):
        raise ValueError('Taxonomy source reference mismatch')
    policy=json.loads((directory/'taxonomy.json').read_text(encoding='utf-8'))
    if policy['taxonomy_version']!=version or policy['schema']!='opensarship-vessel-taxonomy-v1' or manifest['provenance']['taxonomy_policy_sha256']!=json_digest(policy):
        raise ValueError('Taxonomy policy schema/version mismatch')
    rows=[]; ids=set(); image_ids=set()
    for p in sorted((directory/'products').glob('*.json')):
        d=json.loads(p.read_text(encoding='utf-8'))
        if d['schema']!=SCHEMA or d['taxonomy_version']!=version or p.stem!=d['scene_id']:
            raise ValueError(f'Product taxonomy schema/version/ID mismatch: {p}')
        for r in d['observations']:
            if r['scene_id']!=d['scene_id'] or r['observation_id'] in ids:
                raise ValueError('Duplicate or misassociated observation in taxonomy labels')
            ids.add(r['observation_id'])
            for a in r['source_labels']['image_annotations']:
                for iid in a['image_ids']:
                    if iid in image_ids: raise ValueError('Duplicate image association in taxonomy labels')
                    image_ids.add(iid)
            rows.append({'observation_id':r['observation_id'],'taxonomy_version':version,
                         **{'taxonomy_'+k:v for k,v in r['harmonized'].items()},
                         'taxonomy_source_labels':r['source_labels']})
    if len(rows)!=manifest['observations'] or len(rows)!=ref['counts']['observations'] or len(image_ids)!=manifest['images'] or len(image_ids)!=ref['counts']['images']:
        raise ValueError('Taxonomy label population mismatch')
    return pd.DataFrame(rows).sort_values('observation_id').reset_index(drop=True)
