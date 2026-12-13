"""Supplementary observation graph and conservative static metadata recovery.

No source mutation, no rekeying, no new split, no independent ground-truth claim.
The published graph retains candidate memberships, evidence edges and all images.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from statistics import median
import hashlib
import json
import math
import re
import tempfile

import pandas as pd

from . import acquisition as acq
from . import taxonomy as io
from . import source_taxonomies as tax
from .pipeline import load_tables
from .runtime import progress

VERSION = '0.1.4'
MINIMUM_INDEPENDENT_DONOR_TAKES = 1
SCHEMA = 'opensarship-observation-reconstruction-v1'
# (absolute tolerance, relative tolerance, unit). These are conservative
# research screening thresholds, not calibrated measurement error models.
STATIC_FIELDS = {
    'ais_length_m': (1.0, .02, 'm'),
    'ais_width_m': (.5, .02, 'm'),
    'mt_length_overall_m': (1.0, .02, 'm'),
    'mt_width_extreme_m': (.5, .02, 'm'),
    'mt_gross_tonnage': (1.0, .01, 'gross tonnage (dimensionless)'),
    'mt_deadweight_t': (1.0, .01, 't'),
    'mt_year_built': (0.0, 0.0, 'year'),
}
RAW_STATIC = {'ais_length_m':'raw_AISShipInformation__Length', 'ais_width_m':'raw_AISShipInformation__Width',
              'mt_length_overall_m':'raw_MarineTrafficInformation__Length_overall',
              'mt_width_extreme_m':'raw_MarineTrafficInformation__Width_extreme',
              'mt_gross_tonnage':'raw_MarineTrafficInformation__Gross_tonnage',
              'mt_deadweight_t':'raw_MarineTrafficInformation__Deadweight',
              'mt_year_built':'raw_MarineTrafficInformation__Year_built'}
DYNAMIC_FIELDS = ('sar_datetime_utc', 'ais_datetime_utc', 'sar_longitude', 'sar_latitude',
                  'ais_longitude', 'ais_latitude', 'ais_projected_longitude', 'ais_projected_latitude',
                  'sar_manual_length_m', 'center_x', 'center_y', 'sar_head_x', 'sar_head_y',
                  'sar_tail_x', 'sar_tail_y', 'sar_upper_left_x', 'sar_upper_left_y',
                  'sar_lower_right_x', 'sar_lower_right_y', 'sar_north_direction_deg',
                  'sar_chip_direction_deg', 'sar_incidence_angle_deg', 'sar_elevation_angle_deg',
                  'sar_slant_range_time_raw', 'ais_navigation_status_code', 'ais_rate_of_turn_raw',
                  'ais_speed_over_ground_raw', 'ais_course_over_ground_raw', 'ais_true_heading_raw',
                  'ais_position_accuracy_code', 'ais_draught_raw', 'match_length_error_m',
                  'match_length_error_rate', 'match_distance_error_m', 'noise_interference',
                  'noise_port', 'noise_multi_ship')
PRODUCT_FIELDS = ('scene_id', 'dataset', 'product_type', 'data_take_group_id', 'polarization_code',
                  'range_pixel_spacing_m', 'azimuth_pixel_spacing_m', 'metadata_raster_width_px',
                  'metadata_raster_height_px', 'metadata_polarization_status')
GROUP_FIELDS = ('canonical_observation_id', 'vessel_candidate_group_id', 'data_take_group_id',
                'split_group_acquisition_id', 'split_group_vessel_id', 'split_group_id')
# Proposals only: no alteration of completed AIS taxonomy, no new observed codes.
ROUGH_MT = {
    'Heavy Lift Vessel': ('cargo_or_specialized_work', (70, 17), 'Transport versus heavy-lift construction role unresolved'),
    'Tug/Supply Vessel': ('tug_or_support', (52, 14), 'Dual-purpose label'),
    'Motor Hopper': ('dredging_support', (), 'Hopper barge or dredging support; not necessarily a dredger'),
    'Supply Vessel': ('support_vessel', (14,), 'Offshore context not established'),
    'Pleasure Craft': ('pleasure_craft', (37,), 'Motor-craft qualifier not established'),
    'Pipelay Crane Vessel': ('pipe_layer_or_construction', (7, 17), 'Multiple plausible operational roles'),
    'Work Vessel': ('special_purpose_or_support', (), 'Insufficient detail for a code'),
    'Accommodation Vessel': ('accommodation_or_support', (), 'Not necessarily passenger transport'),
    'Special Craft': ('special_craft', (), 'Broad category only'),
    'Standby Safety Vessel': ('safety_or_support', (51, 14), 'Search/rescue role not established'),
    'Drilling Jack Up': ('offshore_structure_review', (), 'May be a mobile offshore structure; object review required'),
}


def scalar(v):
    if isinstance(v, (pd.Timestamp,)):
        return None if pd.isna(v) else v.isoformat()
    if isinstance(v, (tuple, list)):
        return [scalar(x) for x in v]
    if isinstance(v, dict):
        return {str(k): scalar(x) for k, x in v.items()}
    x = io.scalar(v)
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def rows(frame):
    return [{k: scalar(v) for k, v in r.items()} for r in frame.to_dict('records')]


def unique(frame, key):
    if key not in frame or frame[key].isna().any() or frame[key].duplicated().any():
        raise ValueError(f'Invalid or duplicate key: {key}')
    return {r[key]: r for r in rows(frame)}


def number(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(v)
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError):
        return None


def year_of(r):
    t = r.get('sar_datetime_utc')
    return int(t[:4]) if isinstance(t, str) and re.match(r'^\d{4}-', t) else None


def valid_value(r, field, *, recipient=None):
    n = number(r.get(field))
    if n is None:
        return None
    if field == 'mt_year_built':
        years = [year_of(r), year_of(recipient or r)]
        if n != int(n) or n < 1800 or any(y is None or n > y for y in years):
            return None
        return int(n)
    pairs = {'ais_length_m': ('ais_length_m', 'ais_width_m'), 'ais_width_m': ('ais_length_m', 'ais_width_m'),
             'mt_length_overall_m': ('mt_length_overall_m', 'mt_width_extreme_m'),
             'mt_width_extreme_m': ('mt_length_overall_m', 'mt_width_extreme_m')}
    if field in pairs:
        l, w = (number(r.get(k)) for k in pairs[field])
        if l is not None and w is not None and w > l:
            return None
    return n


def direct_identity(a, b):
    keys = ('identity_mmsi', 'identity_imo')
    if not a['flag_has_identity_evidence'] or not b['flag_has_identity_evidence']:
        return []
    if a['flag_identity_conflict'] or b['flag_identity_conflict']:
        return []
    if a['identity_imo'] is not None and a['identity_imo']==b['identity_imo']:
        return ['identity_imo']
    if any(a[k] is not None and b[k] is not None and a[k] != b[k] for k in keys):
        return []
    return [k for k in keys if a[k] is not None and a[k] == b[k]]


def object_status(t):
    mt = t['source_taxonomies']['marinetraffic']
    if mt['status'] == 'non_vessel_reported':
        return 'reported_non_vessel'
    if mt.get('historical_label') == 'Drilling Jack Up':
        return 'reported_ambiguous_offshore_structure'
    return 'ship_candidate_not_independently_verified'


def rough_ais_candidate(t, policy):
    if t['completed']['ais']['classification'] is not None:
        return None
    c = t['completed']['marinetraffic']['classification']
    if c is None or object_status(t) == 'reported_non_vessel':
        return None
    label = c['type']
    if label not in ROUGH_MT:
        return None
    group, codes, reason = ROUGH_MT[label]
    return {'status': 'provisional_review_only', 'input_mt_type': label,
            'provisional_group': group, 'reason': reason,
            'candidate_modern_codes': [{'code': i, **policy['current_ais_codes'][str(i)]} for i in codes],
            'assigned_ais_code': None, 'ground_truth_verified': False}


def tolerance(field, center):
    absolute, relative, _ = STATIC_FIELDS[field]
    return max(absolute, relative * abs(center))


def static_candidate(recipient, group, field, objects):
    """Only original direct-identifier donors in independent data-takes.

    Require >=1 distinct donor take, excluding the recipient's entire take;
    single-take support is explicitly marked and is not independent truth;
    compare all valid observations (not only take medians) before consensus.
    Never copy a voyage-specific value or infer through another inferred value.
    """
    oid = recipient['observation_id']
    if objects[oid] != 'ship_candidate_not_independently_verified' or any(
        objects[r['observation_id']] != 'ship_candidate_not_independently_verified' for r in group):
        return None, 'object_review'
    if not recipient['flag_has_identity_evidence'] or any(r['flag_identity_conflict'] for r in group):
        return None, 'identity_unavailable_or_conflict'
    take = recipient['data_take_group_id']
    if take is None:
        return None, 'recipient_take_unavailable'
    donors = []
    by_take = defaultdict(list)
    for r in group:
        if r['observation_id'] == oid or r['data_take_group_id'] in (None, take):
            continue
        basis = direct_identity(recipient, r)
        if not basis:
            continue
        value = valid_value(r, field, recipient=recipient)
        if value is None:
            continue
        donors.append({'observation_id': r['observation_id'], 'data_take_group_id': r['data_take_group_id'],
                       'acquisition_time': r.get('sar_datetime_utc'), 'observed_value': value,
                       'identity_match_basis': basis})
        by_take[r['data_take_group_id']].append(value)
    if len(by_take) < MINIMUM_INDEPENDENT_DONOR_TAKES:
        return None, 'insufficient_independent_donor_takes'
    values = [d['observed_value'] for d in donors]
    center = median([median(v) for v in by_take.values()])
    if max(values) - min(values) > tolerance(field, center):
        return None, 'donor_value_conflict'
    if field == 'mt_year_built':
        center = int(center)
    return {'value': center, 'provenance': 'same_vessel_observed_donors',
            'donor_data_take_count': len(by_take),
            'donor_support': 'single_independent_take' if len(by_take)==1 else 'multiple_independent_takes', 'donors': sorted(donors, key=lambda d: d['observation_id']),
            'donor_min': min(values), 'donor_max': max(values),
            'consensus_tolerance': tolerance(field, center), 'ground_truth_verified': False}, 'filled'


def _jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='\n') as f:
        for r in records:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n')


def image_links(images, characteristics, eligibility, observations):
    im = unique(images[['image_id','observation_id','source_image_id','scene_id','xml_record_id','dataset','source_dataset','image_representation','resolved_polarization','content_status','source_image_link_status','file_sha256','relative_path']], 'image_id')
    char = unique(characteristics[['image_id','observation_id','source_image_id','image_width_px','image_height_px','image_area_px','image_channel_count','native_dtype','decode_status','source_hash_status','flag_all_zero','nonfinite_value_count']], 'image_id')
    eligible = unique(eligibility, 'image_id')
    if set(im) != set(char) or set(im) != set(eligible):
        raise ValueError('Image characterization/eligibility coverage differs')
    links = []; by_obs = defaultdict(list); patch = {}
    for iid, r in sorted(im.items()):
        oid = r['observation_id']; sid = r['source_image_id']
        if oid not in observations or sid not in im or im[sid]['observation_id'] != oid:
            raise ValueError('Orphan or cross-observation image/source link')
        if r['source_dataset'] != observations[oid]['dataset']:
            raise ValueError('Source dataset link differs')
        if r['scene_id'] != observations[oid]['scene_id'] or r['xml_record_id'] != observations[oid]['xml_record_id']:
            raise ValueError('Image scene/XML link differs')
        for key in ('resolved_polarization',):
            if r[key] != im[sid][key]:
                raise ValueError('Source polarization mismatch')
        rel = r['relative_path'].replace('\\', '/')
        p = PurePosixPath(rel)
        if p.is_absolute() or '..' in p.parts or ':' in rel:
            raise ValueError('Unsafe relative image path')
        c, e = char[iid], eligible[iid]
        if c['observation_id'] != oid or c['source_image_id'] != sid:
            raise ValueError('Characterization image linkage differs')
        x = {k: r[k] for k in ('image_id','observation_id','source_image_id','scene_id','xml_record_id',
                                'dataset','source_dataset','image_representation','resolved_polarization',
                                'content_status','source_image_link_status','file_sha256')}
        x['relative_path'] = rel
        x['dataset_relative_path'] = {'OpenSARShip-1':'OpenSARShip_1','OpenSARShip-2':'OpenSARShip_2','OpenSARShip-uint8':'OpenSARShip_uint8'}[r['dataset']] + '/' + rel
        x['product_type'] = observations[oid]['product_type']
        x['characterization'] = {k: c[k] for k in ('image_width_px','image_height_px','image_area_px',
             'image_channel_count','native_dtype','decode_status','source_hash_status','flag_all_zero','nonfinite_value_count')}
        x['research_eligibility'] = {k:v for k,v in e.items() if k != 'image_id'}
        # A rendered RGB view cannot rescue an observation with a degenerate native patch.
        if r['image_representation'] == 'Patch':
            if oid in patch:
                raise ValueError('Multiple original Patch images')
            patch[oid] = bool(not e['flag_research_excluded'] and c['decode_status']=='ok' and
                c['source_hash_status']=='match' and (number(c['image_area_px']) or 0)>1 and
                c['flag_all_zero'] is False and c['nonfinite_value_count']==0)
        by_obs[oid].append(iid); links.append(x)
    if set(by_obs) != set(observations) or set(patch) != set(observations):
        raise ValueError('Observation image/patch coverage differs')
    return links, by_obs, patch


def _validate_taxonomy(taxonomy, observations, links):
    t = {r['observation_id']: r for r in taxonomy}
    if len(t) != len(taxonomy) or set(t) != set(observations):
        raise ValueError('Taxonomy observation coverage differs')
    seen = set()
    for oid, r in t.items():
        o = observations[oid]
        for k in ('scene_id','xml_record_id','canonical_observation_id','vessel_candidate_group_id'):
            if r[k] != o[k]:
                raise ValueError(f'Taxonomy {k} mismatch for {oid}')
        identity=r.get('identity')
        if identity is not None:
            for k in ('identity_mmsi','identity_imo','flag_has_identity_evidence','flag_identity_conflict','data_take_group_id'):
                if identity[k] != o[k]:raise ValueError(f'Taxonomy identity {k} mismatch for {oid}')
        ids = [iid for ann in r['source_labels']['image_annotations'] for iid in ann['image_ids']]
        if len(ids) != len(set(ids)) or set(ids) != set(links[oid]) or seen.intersection(ids):
            raise ValueError('Taxonomy image membership differs')
        seen.update(ids)
    return t


def build_reconstruction(observations, images, characteristics, eligibility, taxonomy,
                         identity_edges, cross_product_edges, split_edges, policy):
    """Construct normalized graph and task candidate views from verified tables."""
    required = set(GROUP_FIELDS + PRODUCT_FIELDS + ('xml_record_id','identity_mmsi','identity_imo',
        'flag_has_identity_evidence','flag_identity_conflict','sar_datetime_utc', 'sar_manual_length_m')) | set(STATIC_FIELDS)
    missing = required-set(observations.columns)
    if missing:
        raise ValueError(f'Compiled observation fields missing: {sorted(missing)}')
    cols = sorted(required | {'observation_id'} | {k for k in observations.columns if k in DYNAMIC_FIELDS or k.startswith('status_') or k=='flag_canonical_component_conflict' or k in RAW_STATIC.values()})
    obs = unique(observations[cols], 'observation_id')
    if any(r[k] is None for r in obs.values() for k in GROUP_FIELDS+('scene_id','xml_record_id')):
        raise ValueError('Missing canonical grouping or source key')
    if len({r['xml_record_id'] for r in obs.values()}) != len(obs):
        raise ValueError('Duplicate XML observation records')
    links, by_obs, patch = image_links(images, characteristics, eligibility, obs)
    taxa = _validate_taxonomy(taxonomy, obs, by_obs)
    objects = {oid: object_status(t) for oid,t in taxa.items()}
    groups = {k: defaultdict(list) for k in GROUP_FIELDS}
    products = {}
    for oid,r in sorted(obs.items()):
        for k,g in groups.items(): g[r[k]].append(r)
        p = {k:r[k] for k in PRODUCT_FIELDS}
        if r['scene_id'] in products and products[r['scene_id']] != p:
            raise ValueError('Inconsistent product metadata')
        products[r['scene_id']] = p
    evidence = {}
    for name, frame in [('vessel_identity_edges',identity_edges),('cross_product_edges',cross_product_edges),('split_constraint_edges',split_edges)]:
        records=rows(frame)
        for r in records:
            a,b=r['observation_id_a'],r['observation_id_b']
            if a == b or a not in obs or b not in obs: raise ValueError(f'Orphan/self edge: {name}')
            if name == 'vessel_identity_edges':
                if obs[a]['vessel_candidate_group_id'] != obs[b]['vessel_candidate_group_id'] or r['evidence_type'] not in ('identity_mmsi','identity_imo') or obs[a][r['evidence_type']] != r['evidence_value'] or obs[b][r['evidence_type']] != r['evidence_value']:
                    raise ValueError('Identity edge contradicts original evidence')
            if name == 'cross_product_edges' and r.get('flag_mutually_unique_strong') and not (obs[a].get('flag_canonical_component_conflict') or obs[b].get('flag_canonical_component_conflict')):
                if obs[a]['canonical_observation_id'] != obs[b]['canonical_observation_id']:
                    raise ValueError('Accepted canonical edge differs from candidate membership')
            if name == 'split_constraint_edges' and obs[a]['split_group_id'] != obs[b]['split_group_id']:
                raise ValueError('Split constraint crosses strict group')
        evidence[name] = sorted(records,key=io.json_digest)
    records=[]; audit=[]; holdout=defaultdict(Counter); cohorts=defaultdict(list); counts=defaultdict(Counter)
    for oid,r in progress(sorted(obs.items()),total=len(obs),desc='Reconstruct observations and evaluate static metadata'):
        t=taxa[oid]; group=groups['vessel_candidate_group_id'][r['vessel_candidate_group_id']]
        obj=objects[oid]; ship_ok=obj=='ship_candidate_not_independently_verified' and patch[oid]
        a=t['completed']['ais']; m=t['completed']['marinetraffic']
        availability = ('both' if a['classification'] is not None and m['classification'] is not None else
                        'ais_only' if a['classification'] is not None else 'marinetraffic_only' if m['classification'] is not None else 'neither')
        rough=rough_ais_candidate(t,policy)
        fields={}
        for field,(_,_,unit) in STATIC_FIELDS.items():
            original=r[field]; valid=valid_value(r,field)
            candidate,status=static_candidate(r,group,field,objects)
            if original is not None:
                if valid is not None:
                    if candidate:
                        h=holdout[field];h['assessable']+=1
                        h['within_tolerance']+=abs(candidate['value']-valid)<=tolerance(field,valid)
                        h['absolute_error_sum']+=abs(candidate['value']-valid)
                    holdout[field]['observed_valid']+=1
                    value={'value':valid,'provenance':'observed_source','ground_truth_verified':False}
                else:
                    value={'value':None,'provenance':'invalid_observed_review','ground_truth_verified':False}
                status='not_missing' if valid is not None else 'invalid_observed_review'
            else:
                value=candidate or {'value':None,'provenance':'unavailable','ground_truth_verified':False}
                if candidate: audit.append({'observation_id':oid,'field':field,**candidate})
            fields[field]={'unit':unit,'original':original,'raw_xml':r.get(RAW_STATIC[field]),'original_valid':valid is not None,
                           'normalization_status':r.get('status_'+field), 'completed':value,'recovery_status':status}
            counts[field][value['provenance']]+=1
        def usable(field, observed):
            f=fields[field]
            return f['original_valid'] if observed else f['completed']['value'] is not None
        def pair(l,w,observed):
            if not usable(l,observed) or not usable(w,observed): return False
            key='original' if observed else 'completed'
            x,y=fields[l][key],fields[w][key]
            if not observed:x,y=x['value'],y['value']
            return y<=x
        task={'ais_class_observed':ship_ok and a['provenance']=='observed_source',
              'mt_class_observed':ship_ok and m['provenance']=='observed_source',
              'ais_class_completed':ship_ok and a['classification'] is not None,
              'mt_class_completed':ship_ok and m['classification'] is not None,
              'sar_manual_length_observed':ship_ok and number(r['sar_manual_length_m']) is not None}
        for field in STATIC_FIELDS:
            task[field+'_observed']=ship_ok and usable(field,True)
            task[field+'_completed']=ship_ok and usable(field,False)
        for src,l,w in [('ais','ais_length_m','ais_width_m'),('mt','mt_length_overall_m','mt_width_extreme_m')]:
            task[src+'_geometry_observed']=ship_ok and pair(l,w,True)
            task[src+'_geometry_completed']=ship_ok and pair(l,w,False)
            if usable(l,False) and usable(w,False) and not pair(l,w,False):
                # Do not expose a contradictory completed pair as task-ready; keep evidence.
                task[l+'_completed']=task[w+'_completed']=False
                cohorts['completed_geometry_conflict_review'].append(oid)
        # These are review/task cohorts, explicitly not TRAIN/TEST memberships.
        cohorts['classification_'+availability].append(oid)
        if obj != 'ship_candidate_not_independently_verified': cohorts[obj].append(oid)
        if rough: cohorts['rough_ais_review'].append(oid)
        if not patch[oid]: cohorts['native_patch_quality_review'].append(oid)
        if availability=='neither' and not any(task[k] for k in ('sar_manual_length_observed','ais_length_m_observed','ais_width_m_observed','mt_length_overall_m_observed','mt_width_extreme_m_observed')):
            cohorts['classification_and_dimension_unavailable_for_review'].append(oid)
        records.append({'observation_id':oid,'scene_id':r['scene_id'],'xml_record_id':r['xml_record_id'],
            'dataset':r['dataset'], **{k:r[k] for k in GROUP_FIELDS},
            'identity':{k:r[k] for k in ('identity_mmsi','identity_imo','flag_has_identity_evidence','flag_identity_conflict')},
            'image_ids':by_obs[oid], 'object_status':obj,'classification_availability':availability,
            'taxonomy':{'source_product_version':tax.VERSION,'completed':t['completed'],'source_disagreement':t['source_disagreement'],
                        'original':t['source_taxonomies']},'rough_ais_candidate':rough,
            'static_attributes':fields,'observation_attributes':{k:r.get(k) for k in DYNAMIC_FIELDS},
            'native_patch_candidate':patch[oid],'task_candidates':task,'ground_truth_verified':False})
    for field,h in holdout.items():
        h['mean_absolute_error']=h.pop('absolute_error_sum',0)/h['assessable'] if h['assessable'] else None
    for k in ('classification_both','classification_ais_only','classification_marinetraffic_only','classification_neither','reported_non_vessel','reported_ambiguous_offshore_structure','rough_ais_review','native_patch_quality_review','classification_and_dimension_unavailable_for_review','completed_geometry_conflict_review'):
        cohorts.setdefault(k,[])
    cohorts={k:sorted(set(v)) for k,v in cohorts.items()}
    summary={'observations':len(records),'images':len(links),'products':len(products),
             'groups':{k:len(g) for k,g in groups.items()},'edges':{k:len(v) for k,v in evidence.items()},
             'cohorts':{k:len(v) for k,v in sorted(cohorts.items())},
             'static_attribute_provenance':{k:dict(v) for k,v in counts.items()},
             'static_recovery_support_counts':dict(Counter(a['donor_support'] for a in audit)),
             'independent_data_take_holdout':{k:dict(v) for k,v in holdout.items()},
             'task_candidates':dict(Counter(k for r in records for k,v in r['task_candidates'].items() if v)),
             'classification_neither_original_field_availability':dict(Counter(k for r in records if r['classification_availability']=='neither' for k in STATIC_FIELDS if r['static_attributes'][k]['original'] is not None)),
             'classification_neither_observation_attribute_availability':dict(Counter(k for r in records if r['classification_availability']=='neither' for k,v in r['observation_attributes'].items() if v is not None)),
             'classification_neither_task_candidates':dict(Counter(k for r in records if r['classification_availability']=='neither' for k,v in r['task_candidates'].items() if v)),
             'split_assignments_changed':False,'ground_truth_verified':False}
    group_index={k:[{k:gid,'observation_ids':[r['observation_id'] for r in rs],
                      'scene_ids':sorted({r['scene_id'] for r in rs}),
                      'data_take_ids':sorted({r['data_take_group_id'] for r in rs}),
                      'identity_conflict':any(r['flag_identity_conflict'] for r in rs)} for gid,rs in sorted(g.items())] for k,g in groups.items()}
    variation=defaultdict(Counter)
    for g in group_index['vessel_candidate_group_id']:
        rs=groups['vessel_candidate_group_id'][g['vessel_candidate_group_id']]
        g['observed_static_variation']={}
        for field in STATIC_FIELDS:
            takes=defaultdict(list)
            for row in rs:
                v=valid_value(row,field)
                if v is not None and row['data_take_group_id'] is not None:
                    takes[row['data_take_group_id']].append(v)
            if not takes: continue
            values=[v for vs in takes.values() for v in vs];center=median([median(vs) for vs in takes.values()])
            spread=max(values)-min(values);exceeds=spread>tolerance(field,center)
            g['observed_static_variation'][field]={'observations':len(values),'data_take_count':len(takes),
                'minimum':min(values),'maximum':max(values),'range':spread,'median_of_take_medians':center,
                'exceeds_screening_tolerance':exceeds}
            if len(takes)>1:
                variation[field]['multi_take_groups']+=1
                variation[field]['multi_take_groups_exceeding_tolerance']+=int(exceeds)
    summary['static_variation_by_vessel_group']={k:dict(v) for k,v in variation.items()}
    return {'records':records,'images':links,'products':list(products.values()),'groups':group_index,
            'edges':evidence,'completion_audit':audit,'cohorts':dict(cohorts),'summary':summary}


def write_reconstruction(root, result, provenance):
    root=Path(root).resolve(); parent=root
    for part in ('enhancements','metadata','observation_reconstruction'):
        parent=parent/part;parent.mkdir(exist_ok=True);acq.check_plain(parent)
    final=parent/('v'+VERSION); lock=parent/'.write_lock';lock.mkdir();stage=None
    try:
        stage=Path(tempfile.mkdtemp(prefix='.stage-',dir=parent))
        by_scene=defaultdict(list)
        for r in result['records']:by_scene[r['scene_id']].append(r)
        for scene, records in progress(sorted(by_scene.items()),total=len(by_scene),desc='Write reconstructed observations'):
            if not re.fullmatch(r'[A-Za-z0-9_-]+',scene):raise ValueError('Unsafe scene ID')
            io._json(stage/'products'/f'{scene}.json',{'schema':SCHEMA,'version':VERSION,'scene_id':scene,'observations':records})
        _jsonl(stage/'image_links.jsonl', result['images'])
        io._json(stage/'product_index.json',result['products'])
        for k,v in result['groups'].items(): _jsonl(stage/'relations'/f'{k}.jsonl',v)
        for k,v in result['edges'].items(): _jsonl(stage/'relations'/f'{k}.jsonl',v)
        io._json(stage/'completion_audit.json',result['completion_audit'])
        io._json(stage/'cohorts.json',result['cohorts']);io._json(stage/'summary.json',result['summary'])
        io._json(stage/'rough_ais_review.json',[{'observation_id':r['observation_id'],**r['rough_ais_candidate']} for r in result['records'] if r['rough_ais_candidate']])
        io._json(stage/'policy.json',{'static_fields':{k:{'absolute_tolerance':v[0],'relative_tolerance':v[1],'unit':v[2]} for k,v in STATIC_FIELDS.items()},'minimum_independent_donor_takes':MINIMUM_INDEPENDENT_DONOR_TAKES,'recipient_take_excluded':True,'rough_mt_review_only':ROUGH_MT,'candidate_flags_not_final_benchmark':True})
        io._json(stage/'manifest.json',{'schema':SCHEMA,'version':VERSION,'provenance':provenance,
                 'observations':result['summary']['observations'],'images':result['summary']['images'],'files':io._tree_hashes(stage)})
        if final.exists() or final.is_symlink():
            acq.check_plain(final)
            if not final.is_dir() or io._tree_hashes(final)!=io._tree_hashes(stage):raise FileExistsError(f'Existing reconstruction differs: {final}; preserve and review')
            print(f'Existing observation reconstruction verified: {final}')
        else:acq.publish_directory(stage,final);stage=None
        return final,result['summary']
    finally:
        if stage is not None:acq.cleanup_owned(stage)
        lock.rmdir()


def _read_taxonomy(root):
    """Verify the established taxonomy product before reading full records."""
    directory=root/'enhancements/metadata/vessel_taxonomy'/('v'+tax.VERSION)
    if not directory.is_dir():raise FileNotFoundError('Run scripts/build_enhancements.py --offline first')
    tax.load_vessel_taxonomy_labels(root)
    manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'))
    policy=tax.load_source_taxonomy(root)
    if manifest['provenance']['taxonomy_policy_sha256'] != io.json_digest(policy):
        raise ValueError('Published taxonomy differs from current source policy')
    records=[]
    for p in sorted((directory/'products').glob('*.json')):
        records.extend(json.loads(p.read_text(encoding='utf-8'))['observations'])
    hashes=io._tree_hashes(directory);hashes.pop('manifest.json')
    if hashes!=manifest['files']:raise ValueError('Taxonomy changed during read')
    return records,policy,manifest


def generate_observation_reconstruction(root,*,offline=False,assume_yes=False,sevenzip=None):
    """Verify source dataset and reuse its scientific ETL; require current taxonomy."""
    from .preparation import require_finalized_dataset,REFERENCE
    root=Path(root).resolve()
    taxonomy,policy,manifest=_read_taxonomy(root)
    cfg=require_finalized_dataset(root,offline=offline,assume_yes=assume_yes,sevenzip=sevenzip)
    t6=load_tables(cfg,6,['df_vessel_identity_edges','df_cross_product_candidates','df_split_constraint_edges'])
    t7=load_tables(cfg,7,['df_compiled','df_compiled_images'])
    t8=load_tables(cfg,8,['df_image_characteristics','df_image_research_eligibility'])
    from .identity_history import effective_observations
    observations=effective_observations(t7['df_compiled'])
    raw=load_tables(cfg,4,['df_ship_raw'])['df_ship_raw']
    additional=[k for k in RAW_STATIC.values() if k not in observations.columns]
    if set(raw.xml_record_id)!=set(observations.xml_record_id) or raw.xml_record_id.duplicated().any():
        raise ValueError('Raw XML record coverage differs')
    if additional:
        observations=observations.merge(raw[['xml_record_id',*additional]],on='xml_record_id',how='left',validate='one_to_one')
    result=build_reconstruction(observations,t7['df_compiled_images'],t8['df_image_characteristics'],t8['df_image_research_eligibility'],taxonomy,t6['df_vessel_identity_edges'],t6['df_cross_product_candidates'],t6['df_split_constraint_edges'],policy)
    ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'));s=result['summary'];c=ref['counts']
    for actual,expected in [(s['observations'],c['observations']),(s['images'],c['images']),
                            (s['groups']['canonical_observation_id'],c['canonical_candidate_groups']),
                            (s['groups']['vessel_candidate_group_id'],c['vessel_candidate_groups']),
                            (s['groups']['data_take_group_id'],c['data_take_groups'])]:
        if actual!=expected:raise ValueError('Reconstruction population differs from approved reference')
    if _read_taxonomy(root)[2]!=manifest:raise ValueError('Taxonomy changed during reconstruction')
    provenance={'reference_sha256':io.json_digest(ref),'source_fingerprints':{k:ref[k]['sha256'] for k in tax.FINGERPRINTS},
                'taxonomy_manifest_sha256':io.json_digest(manifest),
                'generator_sha256':hashlib.sha256(Path(__file__).read_text(encoding='utf-8').encode()).hexdigest()}
    return write_reconstruction(root,result,provenance)


def load_observation_reconstruction(root,*,version=VERSION):
    """Return verified observation records; nested fields remain dictionaries."""
    from .preparation import REFERENCE
    if version!=VERSION:raise ValueError('Unsupported observation reconstruction version')
    root=Path(root).resolve();directory=root
    for part in ('enhancements','metadata','observation_reconstruction','v'+version):
        directory=directory/part;acq.check_plain(directory)
        if not directory.is_dir():raise FileNotFoundError(directory)
    manifest=json.loads((directory/'manifest.json').read_text(encoding='utf-8'));files=io._tree_hashes(directory);files.pop('manifest.json')
    if manifest['schema']!=SCHEMA or manifest['version']!=VERSION or files!=manifest['files']:raise ValueError('Reconstruction manifest differs')
    ref=json.loads((root/REFERENCE).read_text(encoding='utf-8'))
    if manifest['provenance']['reference_sha256']!=io.json_digest(ref):raise ValueError('Reconstruction reference differs')
    taxonomy_manifest=_read_taxonomy(root)[2]
    if manifest['provenance']['taxonomy_manifest_sha256']!=io.json_digest(taxonomy_manifest):raise ValueError('Reconstruction taxonomy lineage differs')
    records=[];seen=set();images=set()
    for p in sorted((directory/'products').glob('*.json')):
        d=json.loads(p.read_text(encoding='utf-8'))
        if d['schema']!=SCHEMA or d['version']!=version or d['scene_id']!=p.stem:raise ValueError('Reconstruction product schema differs')
        for r in d['observations']:
            oid=r['observation_id'];ids=r['image_ids']
            if oid in seen or r['scene_id']!=p.stem or len(set(ids))!=len(ids) or images.intersection(ids):raise ValueError('Duplicate/misassociated reconstruction record')
            seen.add(oid);images.update(ids);records.append(r)
    if len(seen)!=manifest['observations'] or len(images)!=manifest['images'] or len(seen)!=ref['counts']['observations'] or len(images)!=ref['counts']['images']:raise ValueError('Reconstruction population differs')
    return pd.DataFrame(records).sort_values('observation_id').reset_index(drop=True)


def select_reconstructed_images(root, *, observation_ids=None, representation=None,
                                polarization=None, product_type=None, task=None,
                                include_excluded=False):
    """Read verified links and select compatible representations, not a split.

    `task` is a key in task_candidates. Default excludes physically ineligible
    images and observations whose native Patch fails the basic quality screen.
    The caller remains responsible for frozen split membership and task leakage.
    """
    root=Path(root).resolve()
    df=load_observation_reconstruction(root)
    obs={r['observation_id']:r for r in df.to_dict('records')}
    expected={iid:oid for oid,r in obs.items() for iid in r['image_ids']}
    wanted=set(obs) if observation_ids is None else set([observation_ids] if isinstance(observation_ids,str) else observation_ids)
    if not wanted<=set(obs):raise ValueError('Unknown observation IDs requested')
    if task is not None and any(task not in r['task_candidates'] for r in obs.values()):raise ValueError('Unknown task candidate key')
    directory=root/'enhancements/metadata/observation_reconstruction'/('v'+VERSION)
    links=[];seen=set();source_links=[];all_polarizations={}
    with (directory/'image_links.jsonl').open(encoding='utf-8') as f:
        for line in f:
            r=json.loads(line);iid=r['image_id'];oid=r['observation_id']
            if iid in seen or expected.get(iid)!=oid or expected.get(r['source_image_id'])!=oid:
                raise ValueError('Reconstruction image association differs')
            seen.add(iid);all_polarizations[iid]=r['resolved_polarization'];source_links.append((iid,r['source_image_id']))
            if oid not in wanted:continue
            if not include_excluded and (r['research_eligibility']['flag_research_excluded'] or not obs[oid]['native_patch_candidate']):continue
            if task is not None and not obs[oid]['task_candidates'][task]:continue
            if representation is not None and r['image_representation']!=representation:continue
            if polarization is not None and r['resolved_polarization']!=polarization:continue
            if product_type is not None and r['product_type']!=product_type:continue
            links.append(r)
    if seen!=set(expected) or any(all_polarizations[a]!=all_polarizations[b] for a,b in source_links):raise ValueError('Reconstruction image coverage/polarization differs')
    return pd.DataFrame(links)
