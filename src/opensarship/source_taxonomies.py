"""Independent historical/current vessel taxonomy and deterministic completion.

No changes to the canonical ETL. Observed evidence is immutable; inferred values
are supplementary semantic classifications, never synthetic AIS transmissions.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import csv
import hashlib
import json
import re
import tempfile
import pandas as pd
from . import taxonomy as legacy
from . import acquisition as acq
from .pipeline import load_tables, sha256_file
from .runtime import progress

POLICY_PATH='docs/taxonomy/source_taxonomies_v2.json'
SCHEMA='opensarship-source-vessel-labels-v2'
VERSION='0.2.3'
SOURCES=('ais','marinetraffic')
FINGERPRINTS=('file_inventory','image_associations','observation_groups','research_eligibility')
IDENTITY_COLUMNS=['observation_id','identity_mmsi','identity_imo','flag_has_identity_evidence','flag_identity_conflict','data_take_group_id','sar_datetime_utc']
# AIS roles that may change by voyage (towing, dredging, public service etc.)
# are not propagated across acquisition dates by default.
STATIC_AIS={20,30,36,37,40,52,60,70,80}


def load_source_taxonomy(root):
    policy=json.loads((Path(root)/POLICY_PATH).read_text(encoding='utf-8'))
    if policy['schema']!='opensarship-source-taxonomies-v2' or policy['taxonomy_version']!=VERSION:
        raise ValueError('Unsupported source taxonomy schema/version')
    for key in ('historical_ais_codes','current_ais_codes'):
        if set(policy[key])!={str(i) for i in range(256)}: raise ValueError(f'Incomplete AIS codebook: {key}')
    current=policy['current_ais_codes']; mt=policy['mt_historical_label_mapping']; ids=policy['mt_grouped_dictionary']
    for k,v in policy['historical_ais_codes'].items():
        target=v['modern_equivalent']
        if target is not None and current[str(target)]['status']!='assigned': raise ValueError(f'Invalid modern equivalent: {k}')
    for label,v in mt.items():
        g=v['grouped_id']; target=v['modern_ais_equivalent']
        if g is not None and ids.get(str(g))!=v['grouped_name']: raise ValueError(f'Invalid MT grouped ID: {label}')
        if target is not None and current[str(target)]['status']!='assigned': raise ValueError(f'Invalid MT to AIS crosswalk: {label}')
    for code,label in policy['ais_to_mt'].items():
        if policy['historical_ais_codes'][code]['semantic_code'] is None or mt[label]['status']!='informative': raise ValueError(f'Invalid AIS to MT crosswalk: {code}')
    return policy


def parse_ais_byte(raw):
    raw=legacy.scalar(raw)
    if raw is None or str(raw).strip().casefold() in ('','nan','none','null','n/a'):
        return None,'missing'
    text=str(raw).strip()
    # XML source is numeric text; allow exact decimal integer serialization,
    # never round a fractional value or coerce invalid text.
    if not re.fullmatch(r'[+-]?\d+(?:\.0+)?',text): return None,'invalid'
    n=int(text.split('.')[0])
    return (n,'parsed') if 0<=n<=255 else (None,'out_of_range')


def interpret_ais(policy,raw,normalized_code=None,normalized_group=None):
    code,parse_status=parse_ais_byte(raw)
    hist=deepcopy(policy['historical_ais_codes'][str(code)]) if code is not None else {'category':None,'type':None,'status':parse_status,'semantic_code':None,'modern_equivalent':None}
    # Keep the literal 2026 lookup diagnostic separate, not a conversion.
    literal=deepcopy(policy['current_ais_codes'][str(code)]) if code is not None else None
    equivalent=hist['modern_equivalent']; modern=policy['current_ais_codes'][str(equivalent)] if equivalent is not None else None
    usable=hist['semantic_code'] is not None
    return {'raw_xml':legacy.scalar(raw),'raw_byte':code,'parse_status':parse_status,
            'normalized_etl_code':normalized_code,'normalized_etl_group':normalized_group,
            'flag_normalized_code_difference':bool(code is not None and code<100 and normalized_code is not None and normalized_code!=code),
            'historical_standard':'ITU-R M.1371-5 (2014)','historical':hist,
            'literal_current_lookup_not_historical':literal,
            'status':hist['status'],'informative':usable,
            'regional_interpretation_todo':hist['status'] in ('regional_reserved','local_assignment','future_reserved'),
            'classification':{'category':hist['category'],'type':hist['type'],'historical_semantic_code':hist['semantic_code'],
                              'modern_equivalent_code':equivalent,'modern_category':modern['category'] if modern else None,
                              'modern_type':modern['type'] if modern else None} if usable else None}


def interpret_mt(policy,raw,label):
    entry=policy['mt_historical_label_mapping'].get(label) if label is not None else None
    if entry is None:
        status='missing' if label is None or label=='' else 'unmapped_review'
        entry={'provider_family':None,'grouped_id':None,'grouped_name':None,'candidate_grouped_ids':[],'mapping_kind':status,'status':status,'modern_ais_equivalent':None,'translation_kind':None}
    # Preserve unrecognized nonempty labels for review rather than overwrite them.
    usable=entry['status'] in ('informative','non_vessel_reported','unmapped_review')
    return {'raw_xml':legacy.scalar(raw),'historical_label':label,'original_numeric_id':None,
            'current_dictionary_date':'2026-10-16',**deepcopy(entry),'informative':usable,
            'classification':{'category':entry['provider_family'],'type':label,'grouped_type_id':entry['grouped_id'],
                              'grouped_type_name':entry['grouped_name'],'mapping_kind':entry['mapping_kind'],
                              'candidate_grouped_ids':entry['candidate_grouped_ids']} if usable else None}


def original_view(source,evidence):
    return {'classification':deepcopy(evidence['classification']),
            'provenance':'observed_source' if evidence['informative'] else 'unavailable',
            'donor_observation_ids':[], 'ground_truth_verified':False,
            'source_namespace':source,'inferred':False,'completion_status':'observed' if evidence['informative'] else 'pending'}


def _identity_record(row):
    vals={k:legacy.scalar(row[k]) for k in IDENTITY_COLUMNS if k!='sar_datetime_utc'}
    # Use ISO timestamp for temporal context, no implicit temporal equivalence.
    t=row['sar_datetime_utc'];vals['sar_datetime_utc']=None if pd.isna(t) else pd.Timestamp(t).isoformat()
    return vals


def _direct_identity(a,b):
    if not a['flag_has_identity_evidence'] or not b['flag_has_identity_evidence'] or a['flag_identity_conflict'] or b['flag_identity_conflict']: return False
    keys=('identity_mmsi','identity_imo')
    if a['identity_imo'] is not None and a['identity_imo']==b['identity_imo']: return True
    if any(a[k] is not None and b[k] is not None and a[k]!=b[k] for k in keys):return False
    return any(a[k] is not None and a[k]==b[k] for k in keys)


def _static(source,e):
    if source=='ais': return e['historical']['semantic_code'] in STATIC_AIS
    return e['status']=='informative' and e['provider_family'] is not None and e['provider_family'] not in ('Navigation Aids','Platform','Unspecified')


def _key(source,e):
    c=e['classification']
    return c['historical_semantic_code'] if source=='ais' else e['historical_label']


def identity_candidate(record,group,source):
    """Use only direct, accepted identifiers and unanimous ORIGINAL evidence.

    No transitive-only donors, no imputed donors, no majority voting. All
    informative directly matched labels participate in the conflict check.
    Operational AIS roles may be considered in a future time-bounded policy.
    """
    if not record['identity']['flag_has_identity_evidence'] or record['identity']['flag_identity_conflict'] or any(r['identity']['flag_identity_conflict'] for r in group):
        return None,'identity_unavailable_or_conflict'
    peers=[r for r in group if r['observation_id']!=record['observation_id'] and _direct_identity(record['identity'],r['identity'])]
    donors=[r for r in peers if r['source_taxonomies'][source]['informative']]
    if not donors:return None,'no_observed_donor'
    keys={_key(source,r['source_taxonomies'][source]) for r in donors}
    if len(keys)!=1:return None,'donor_label_conflict'
    if not all(_static(source,r['source_taxonomies'][source]) for r in donors):return None,'nonstatic_or_unmapped_donor'
    c=deepcopy(donors[0]['source_taxonomies'][source]['classification'])
    # Remove voyage-specific information: semantic code only, no raw AIS byte,
    # no cargo qualifier or large-tow qualifier copied.
    return {'classification':c,'provenance':'same_vessel_observed_donors','source_namespace':source,
            'donor_observation_ids':sorted(r['observation_id'] for r in donors),
            'donor_data_take_count':len({r['identity']['data_take_group_id'] for r in donors if r['identity']['data_take_group_id'] is not None}),
            'donor_acquisition_times':sorted({r['identity']['sar_datetime_utc'] for r in donors if r['identity']['sar_datetime_utc'] is not None}),
            'identity_match_basis':sorted({k for r in donors for k in ('identity_mmsi','identity_imo') if record['identity'][k] is not None and record['identity'][k]==r['identity'][k]}),
            'ground_truth_verified':False,'inferred':True,'completion_status':'filled'},'filled'


def cross_candidate(policy,source,other):
    """One-way semantic translation of independent observed/same-vessel view.

    Never pass a previously cross-translated view as evidence. No invented
    provider IDs or inferred hazard qualifiers. Unknown mapping -> abstain.
    """
    if other['provenance'] not in ('observed_source','same_vessel_observed_donors') or other['classification'] is None:return None
    c=other['classification']
    if source=='ais':
        mapping=policy['mt_historical_label_mapping'].get(c['type'],{})
        code=mapping.get('modern_ais_equivalent')
        if code is None:return None
        modern=policy['current_ais_codes'][str(code)]
        target={'category':modern['category'],'type':modern['type'],'historical_semantic_code':None,
                'modern_equivalent_code':code,'modern_category':modern['category'],'modern_type':modern['type']}
        kind=mapping['translation_kind']
    else:
        code=c.get('historical_semantic_code')
        label=policy['ais_to_mt'].get(str(code))
        if label is None:
            category=policy['ais_to_mt_category_only'].get(str(code))
            if category is None:return None
            target={'category':category,'type':None,'grouped_type_id':None,'grouped_type_name':None,'mapping_kind':'provider_summary_only','candidate_grouped_ids':[]}
            kind='provider_summary_only'
        else:
            target=interpret_mt(policy,None,label)['classification'];kind='semantic_category_translation'
    return {'classification':target,'provenance':'cross_standard_translation','source_namespace':'marinetraffic' if source=='ais' else 'ais',
            'input_provenance':other['provenance'],'input_classification':deepcopy(c),
            'translation_kind':kind,'donor_observation_ids':list(other['donor_observation_ids']),
            'ground_truth_verified':False,'inferred':True,'completion_status':'filled'}


def comparable_codes_agree(historical_code,modern_code):
    # Compare at the precision of the historical code; newly assigned subtypes
    # must not turn a broad historical report into a contradiction.
    if historical_code==modern_code:return True
    if historical_code in (20,40,60,70,80) and modern_code//10*10==historical_code:return True
    return historical_code==30 and modern_code==38


def hierarchy(source,classification):
    if classification is None:return []
    # Use official category/code names plus legacy leaf; do not fabricate a provider hierarchy ID.
    keys=('category','type') if source=='ais' else ('category','grouped_type_name','type')
    path=[]
    for key in keys:
        value=classification.get(key)
        if value is not None and value not in path:path.append(value)
    return path


def build_source_records(policy,legacy_policy,observations,images):
    # Reuse proven raw evidence extraction (discard the old hybrid result).
    records=legacy.build_records(legacy_policy,observations,images)
    identity={r['observation_id']:_identity_record(r) for r in observations[IDENTITY_COLUMNS].to_dict('records')}
    groups=defaultdict(list)
    for r in records:
        r.pop('harmonized'); r['identity']=identity[r['observation_id']]
        s=r['source_labels']; a=s['ais']; m=s['marinetraffic']
        ais=interpret_ais(policy,a['raw_xml'],a['code'],a['label']); mt=interpret_mt(policy,m['raw_xml'],m['label'])
        r['source_taxonomies']={'ais':ais,'marinetraffic':mt}
        r['completed']={k:original_view(k,e) for k,e in r['source_taxonomies'].items()}
        groups[r['vessel_candidate_group_id']].append(r)
        # The previous broad maps are used only for a diagnostic, not as votes.
        ap=a['path'];mp=m['path']
        hc=ais['historical']['semantic_code'];mc=mt['modern_ais_equivalent']
        comparable=hc is not None and mc is not None
        r['source_disagreement']={'standard_crosswalk_comparable':comparable,
            'standard_crosswalk_disagreement':bool(comparable and not comparable_codes_agree(hc,mc)),
            'legacy_family_comparable':bool(ap and mp),
            'legacy_family_disagreement':bool(ap and mp and ap[0]!=mp[0]),
            'object_disagreement':bool(ais['informative'] and mt['status']=='non_vessel_reported')}
        # Legacy project-defined paths are diagnostic only; do not present them as
        # current source-standard classifications. Keep original evidence fields.
        r['source_labels']={'ais':{k:a[k] for k in ('label','raw_xml','code','expected_label_from_code','reporting_qualifier_digit','flag_large_tow_code')},
                            'marinetraffic':{k:m[k] for k in ('label','raw_xml','provider_id')},
                            'patch_filename_label':s['patch_filename_label'],
                            'image_annotations':[{k:x[k] for k in ('source','representation','label','image_ids')} for x in s['image_annotations']]}
    # Stage 1: all source-specific identity candidates are based on original evidence.
    holdout=Counter()
    for r in progress(records,total=len(records),desc='Evaluate same-vessel label completion'):
        group=groups[r['vessel_candidate_group_id']]
        for source in SOURCES:
            e=r['source_taxonomies'][source]
            candidate,status=identity_candidate(r,group,source)
            r.setdefault('identity_review',{})[source]=status
            if e['informative']:
                if candidate and _static(source,e):
                    truth=e['classification']; pred=candidate['classification']
                    holdout[(source,'assessable')]+=1
                    holdout[(source,'agreement' if pred==truth else 'disagreement')]+=1
            elif candidate:r['completed'][source]=candidate
    # Stage 2: use a frozen snapshot of stage-1 views; no bidirectional circular inference.
    cross_eval=Counter()
    for r in records:
        before=deepcopy(r['completed'])
        for source,other_source in [('ais','marinetraffic'),('marinetraffic','ais')]:
            other=before[other_source]; candidate=cross_candidate(policy,source,other)
            if r['source_taxonomies'][source]['informative']:
                # Crosswalk comparisons are diagnostics of observed labels, not accuracy against truth.
                if candidate and other['provenance']=='observed_source':
                    truth=before[source]['classification']; pred=candidate['classification']
                    if truth['category'] is not None and pred['category'] is not None:
                        cross_eval[(source,'comparable')]+=1
                        cross_eval[(source,'category_agreement' if truth['category']==pred['category'] else 'category_disagreement')]+=1
            elif before[source]['classification'] is None:
                if candidate:r['completed'][source]=candidate
                else:r['completed'][source]['completion_status']='unresolved'
        for source in SOURCES:
            r['completed'][source]['hierarchy_path']=hierarchy(source,r['completed'][source]['classification'])
    diagnostics={'same_vessel_holdout':{s:{k:holdout[s,k] for k in ('assessable','agreement','disagreement')} for s in SOURCES},
                 'observed_crosswalk_agreement':{s:{k:cross_eval[s,k] for k in ('comparable','category_agreement','category_disagreement')} for s in SOURCES}}
    return records,diagnostics


def summarize(records,diagnostics):
    summary={'schema':SCHEMA,'taxonomy_version':VERSION,'observations':len(records),'products':len({r['scene_id'] for r in records}),
             'images':sum(len(a['image_ids']) for r in records for a in r['source_labels']['image_annotations']),
             'source_disagreements':sum(r['source_disagreement']['legacy_family_disagreement'] for r in records),
             'object_disagreements':sum(r['source_disagreement']['object_disagreement'] for r in records),
             'standard_crosswalk_comparable':sum(r['source_disagreement']['standard_crosswalk_comparable'] for r in records),
             'standard_crosswalk_disagreements':sum(r['source_disagreement']['standard_crosswalk_disagreement'] for r in records),
             'diagnostics':diagnostics,'ground_truth_verified':False}
    for s in SOURCES:
        orig=Counter(r['source_taxonomies'][s]['status'] for r in records)
        prov=Counter(r['completed'][s]['provenance'] for r in records)
        categories=Counter((r['completed'][s]['classification'] or {}).get('category') or 'unresolved_or_unmapped' for r in records)
        summary[s]={'original_status_counts':dict(orig),'completion_provenance_counts':dict(prov),'category_counts':dict(categories),
                    'informative_original':sum(r['source_taxonomies'][s]['informative'] for r in records),
                    'classification_available_after_completion':sum(r['completed'][s]['classification'] is not None for r in records),
                    'identity_review_counts':dict(Counter(r['identity_review'][s] for r in records)),
                    'missing_original_identity_review_counts':dict(Counter(r['identity_review'][s] for r in records if not r['source_taxonomies'][s]['informative']))}
    return summary


def _write_csv(path,rows,fields):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)


def write_source_labels(root,records,policy,provenance,diagnostics):
    root=Path(root).resolve(); parent=root
    for part in ('enhancements','metadata','vessel_taxonomy'):
        parent=parent/part;parent.mkdir(exist_ok=True);acq.check_plain(parent)
    final=parent/('v'+VERSION);lock=parent/'.write_lock';lock.mkdir();stage=None
    try:
        stage=Path(tempfile.mkdtemp(prefix='.stage-',dir=parent))
        summary=summarize(records,diagnostics); groups=defaultdict(list); vessels=defaultdict(list); numeric=Counter(); joint=Counter(); mt_support=Counter(); rows=[]; reviews=[]; completion=[]
        for r in records:
            groups[r['scene_id']].append(r);vessels[r['vessel_candidate_group_id']].append(r);a=r['source_taxonomies']['ais'];m=r['source_taxonomies']['marinetraffic'];c=r['completed'];i=r['identity']
            numeric[(a['raw_byte'],a['parse_status'],a['status'])]+=1
            joint[(a['raw_byte'],a['status'],m['historical_label'])]+=1
            mt_support[m['historical_label']]+=1
            rows.append({'observation_id':r['observation_id'],'scene_id':r['scene_id'],'vessel_candidate_group_id':r['vessel_candidate_group_id'],
                         'data_take_group_id':i['data_take_group_id'],'flag_has_identity_evidence':i['flag_has_identity_evidence'],'flag_identity_conflict':i['flag_identity_conflict'],
                         'raw_AISShipInformation__Ship_Type':a['raw_xml'],'ais_ship_type_code':a['normalized_etl_code'],'ais_ship_type_group':a['normalized_etl_group'],
                         'raw_MarineTrafficInformation__Elaborated_type':m['raw_xml'],'mt_elaborated_type':m['historical_label'],
                         'patch_filename_ship_type':r['source_labels']['patch_filename_label']})
            if a['regional_interpretation_todo'] or a['flag_normalized_code_difference'] or c['ais']['classification'] is None or c['marinetraffic']['classification'] is None or any(r['source_disagreement'].get(k) for k in ('legacy_family_disagreement','standard_crosswalk_disagreement','object_disagreement')) or m['status']=='unmapped_review' or m['mapping_kind']=='ambiguous_provider_id':
                reviews.append({'observation_id':r['observation_id'],'ais':a,'marinetraffic':m,'completed':c,'identity_review':r['identity_review'],'source_disagreement':r['source_disagreement']})
            for s in SOURCES:
                if c[s]['inferred']:completion.append({'observation_id':r['observation_id'],'target_source':s,**c[s]})
        for scene,group in progress(sorted(groups.items()),total=len(groups),desc='Write source taxonomy products'):
            if not re.fullmatch(r'[A-Za-z0-9_-]+',scene):raise ValueError('Unsafe scene ID')
            legacy._json(stage/'products'/f'{scene}.json',{'schema':SCHEMA,'taxonomy_version':VERSION,'scene_id':scene,'observations':sorted(group,key=lambda r:r['observation_id'])})
        legacy._json(stage/'taxonomy.json',policy);legacy._json(stage/'summary.json',summary);legacy._json(stage/'review.json',reviews);legacy._json(stage/'completion_audit.json',completion)
        legacy._json(stage/'source_crosswalk.json',[{'historical_label':label,'observations':count,**interpret_mt(policy,None,label)} for label,count in sorted(mt_support.items(),key=lambda x:str(x[0]))])
        vessel_index=[]
        for gid,members in sorted(vessels.items()):
            vessel_index.append({'vessel_candidate_group_id':gid,'observation_ids':sorted(r['observation_id'] for r in members),'canonical_observation_ids':sorted({r['canonical_observation_id'] for r in members}),'identity_conflict':any(r['identity']['flag_identity_conflict'] for r in members),'data_take_count':len({r['identity']['data_take_group_id'] for r in members if r['identity']['data_take_group_id'] is not None}),'observed_ais_types':sorted({str(r['source_taxonomies']['ais']['historical']['type']) for r in members if r['source_taxonomies']['ais']['informative']}),'observed_mt_types':sorted({str(r['source_taxonomies']['marinetraffic']['historical_label']) for r in members if r['source_taxonomies']['marinetraffic']['informative']}),'inferred_ais_count':sum(r['completed']['ais']['inferred'] for r in members),'inferred_mt_count':sum(r['completed']['marinetraffic']['inferred'] for r in members)})
        legacy._json(stage/'vessel_group_index.json',vessel_index)
        legacy._json(stage/'ais_numeric_distribution.json',[{'raw_byte':k[0],'parse_status':k[1],'historical_status':k[2],'observations':v} for k,v in sorted(numeric.items(),key=lambda x:str(x[0]))])
        _write_csv(stage/'taxonomy_source_observations.csv',rows,list(rows[0]) if rows else ['observation_id'])
        _write_csv(stage/'taxonomy_numeric_crosswalk.csv',[{'raw_ais_byte':k[0],'historical_status':k[1],'mt_label':k[2],'observations':v} for k,v in sorted(joint.items(),key=lambda x:str(x[0]))],['raw_ais_byte','historical_status','mt_label','observations'])
        legacy._json(stage/'manifest.json',{'schema':SCHEMA,'taxonomy_version':VERSION,'provenance':provenance,'files':legacy._tree_hashes(stage),'observations':summary['observations'],'images':summary['images']})
        if final.exists() or final.is_symlink():
            acq.check_plain(final)
            if not final.is_dir() or legacy._tree_hashes(final)!=legacy._tree_hashes(stage):raise FileExistsError(f'Existing label product differs: {final}; preserve and review')
            print(f'Existing source taxonomies verified: {final}')
        else:acq.publish_directory(stage,final);stage=None
        return final,summary
    finally:
        if stage is not None:acq.cleanup_owned(stage)
        lock.rmdir()


def generate_vessel_taxonomy(root,*,assume_yes=False,offline=False,sevenzip=None):
    from .preparation import require_finalized_dataset,REFERENCE
    root=Path(root).resolve();policy=load_source_taxonomy(root);old=legacy.load_taxonomy(root)
    cfg=require_finalized_dataset(root,assume_yes=assume_yes,offline=offline,sevenzip=sevenzip)
    tables=load_tables(cfg,7,['df_compiled','df_compiled_images']);ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'))
    from . import identity_history
    records,diagnostics=build_source_records(policy,old,identity_history.effective_observations(tables['df_compiled']),tables['df_compiled_images'])
    if len(records)!=ref['counts']['observations'] or len(tables['df_compiled_images'])!=ref['counts']['images']:raise ValueError('Taxonomy source population differs from approved reference')
    provenance={'reference_sha256':legacy.json_digest(ref),'source_fingerprints':{k:ref[k]['sha256'] for k in FINGERPRINTS},
                'taxonomy_policy_sha256':legacy.json_digest(policy),'legacy_evidence_policy_sha256':legacy.json_digest(old),
                'generator_sha256':legacy.json_digest({p.name:hashlib.sha256(p.read_text(encoding='utf-8').encode('utf-8')).hexdigest() for p in (Path(__file__),Path(legacy.__file__),Path(identity_history.__file__))})}
    return write_source_labels(root,records,policy,provenance,diagnostics)


def load_vessel_taxonomy_labels(root,*,version=VERSION):
    if version=='0.1.0':return legacy.load_vessel_taxonomy_labels(root,version=version)
    if version!=VERSION:raise ValueError('Unsupported source taxonomy version')
    from .preparation import REFERENCE
    root=Path(root).resolve();directory=root
    for part in ('enhancements','metadata','vessel_taxonomy','v'+version):
        directory=directory/part;acq.check_plain(directory)
        if not directory.is_dir():raise FileNotFoundError(directory)
    manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'));actual=legacy._tree_hashes(directory);actual.pop('manifest.json')
    if manifest['schema']!=SCHEMA or manifest['taxonomy_version']!=VERSION or actual!=manifest['files']:raise ValueError('Source taxonomy manifest differs')
    ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'));policy=json.loads((directory/'taxonomy.json').read_text(encoding='utf-8'))
    if manifest['provenance']['reference_sha256']!=legacy.json_digest(ref) or manifest['provenance']['source_fingerprints']!={k:ref[k]['sha256'] for k in FINGERPRINTS} or manifest['provenance']['taxonomy_policy_sha256']!=legacy.json_digest(policy):raise ValueError('Source taxonomy reference/policy differs')
    rows=[];seen=set();images=set()
    for p in sorted((directory/'products').glob('*.json')):
        d=json.loads(p.read_text(encoding='utf-8'))
        if d['schema']!=SCHEMA or d['taxonomy_version']!=VERSION or d['scene_id']!=p.stem:raise ValueError('Product taxonomy mismatch')
        for r in d['observations']:
            oid=r['observation_id']
            if oid in seen or r['scene_id']!=p.stem:raise ValueError('Duplicate or misassociated observation')
            seen.add(oid)
            for a in r['source_labels']['image_annotations']:
                for iid in a['image_ids']:
                    if iid in images:raise ValueError('Duplicate image association')
                    images.add(iid)
            row={'observation_id':oid,'taxonomy_version':VERSION,'source_taxonomies':r['source_taxonomies'],'source_disagreement':r['source_disagreement'],'source_labels':r['source_labels']}
            for s in SOURCES:
                c=r['completed'][s];cls=c['classification'] or {}
                row.update({f'{s}_taxonomy_category':cls.get('category'),f'{s}_taxonomy_type':cls.get('type'),f'{s}_taxonomy_provenance':c['provenance'],f'{s}_taxonomy_inferred':c['inferred']})
                row[f'{s}_taxonomy_hierarchy_path']=c['hierarchy_path']
                row[f'{s}_taxonomy_code']=cls.get('modern_equivalent_code' if s=='ais' else 'grouped_type_id')
            rows.append(row)
    if len(seen)!=manifest['observations'] or len(seen)!=ref['counts']['observations'] or len(images)!=manifest['images'] or len(images)!=ref['counts']['images']:raise ValueError('Taxonomy population mismatch')
    return pd.DataFrame(rows).sort_values('observation_id').reset_index(drop=True)
