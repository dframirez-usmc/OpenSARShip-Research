"""Metadata-backed, non-mutating filename planning and shared filename conventions.

The current policy changes spelling/formatting only; it never chooses a new
vessel class from AIS or MarineTraffic. Paths remain relative to each source.
"""
from __future__ import annotations
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import PurePosixPath
import re
import unicodedata

import pandas as pd
from .runtime import progress

ACQUISITION_IMAGE_PATTERN = re.compile(
    r'^(?P<visual_prefix>Visual_)?(?P<filename_ship_type>.+?)'
    r'_x(?P<center_x>\d+)_y(?P<center_y>\d+)'
    r'(?:_(?P<filename_polarization>vv|vh|hh|hv))?$', re.I)
UINT8_FILENAME_PATTERN = re.compile(
    r'^(?P<filename_int_1_raw>\d+)_(?P<filename_int_2_raw>\d+)'
    r'_(?P<filename_int_3_raw>\d+)_(?P<filename_int_4_raw>\d+)'
    r'_(?P<filename_suffix>.+)$', re.I)
POLARIZATIONS = {'VV', 'VH', 'HH', 'HV'}
SINGLE_POL = {'SV': 'VV', 'SH': 'HH'}
VISUAL = {'Patch_RGB', 'Patch_Uint8'}
# Exact source strings observed in the supplied corpus. This is reversible
# whitespace formatting, NOT a class alias/taxonomy map.
SPACE_LABELS = ('Other Type', 'Dredging or underwater ops', 'Law Enforcement',
                'Pilot Vessel', 'High speed craft', 'Port Tender', 'Wing in ground',
                'Pleasure Craft', 'Search and Rescue vessel', 'Diving ops',
                'Anti-pollution equipment')
FORMATTED_LABELS = {x.replace(' ', '_'): x for x in SPACE_LABELS}


def image_id(dataset, relative_path):
    return 'image|' + hashlib.sha256(json.dumps(
        [dataset, relative_path], ensure_ascii=False, separators=(',', ':')
    ).encode('utf-8')).hexdigest()


def path_key(dataset, relative_path):
    return (dataset.casefold(), unicodedata.normalize('NFC', relative_path).casefold())


def scalar(value):
    return None if value is None or pd.isna(value) else value


def key(row):
    return (row['dataset'], row['relative_path'])


def indexed(frame, cols, name):
    if frame[list(cols)].isna().any().any() or frame.duplicated(list(cols)).any():
        raise ValueError(f'{name}: null or duplicate keys')
    return {tuple(r[c] for c in cols): r for r in frame.to_dict('records')}


def propose_image(row, observation):
    """Return (candidate filename, formatting reasons, review reasons).

    A suffix is inferred only from validated source/observation evidence. Raw
    coordinates and dimension strings are never regenerated from rounded data.
    """
    filename = row['filename']
    p = PurePosixPath(filename)
    stem, ext = p.stem, p.suffix
    reasons, review = [], []
    pol = scalar(row.get('resolved_polarization'))
    code = scalar(row.get('polarization_code'))
    rep = row['image_representation']
    if rep == 'Standalone_Uint8':
        m = UINT8_FILENAME_PATTERN.fullmatch(stem)
        if not m:
            return filename, reasons, ['unrecognized_jpeg_filename']
        g = m.groupdict()
        ints = [g[f'filename_int_{i}_raw'] for i in range(1,5)]
        if any(scalar(row.get(f'filename_int_{i}')) is None or int(v) != int(row[f'filename_int_{i}']) for i,v in enumerate(ints,1)):
            return filename, reasons, ['jpeg_integer_evidence_disagrees']
        if int(ints[0]) != int(observation['center_x']) or int(ints[1]) != int(observation['center_y']):
            return filename, reasons, ['jpeg_coordinate_evidence_disagrees']
        suffix = g['filename_suffix']; new_suffix = suffix
        if suffix.upper() in POLARIZATIONS:
            if suffix.upper() != pol:
                review.append('explicit_polarization_disagrees')
            elif suffix != pol:
                new_suffix = pol; reasons.append('uppercase_polarization')
        elif re.fullmatch(r'y\d+', suffix, re.I):
            if (int(suffix[1:]) == int(ints[1]) and SINGLE_POL.get(code) == pol
                    and pol in POLARIZATIONS
                    and row.get('source_image_link_status') == 'metadata_supported_candidate'
                    and scalar(row.get('source_image_id'))):
                new_suffix = pol; reasons.append('replace_repeated_y_with_verified_single_polarization')
                if row.get('content_status') not in ('exact_native_grayscale','high_native_similarity'):
                    review.append('jpeg_native_content_requires_review')
            else:
                review.append('unverified_numeric_jpeg_suffix')
        else:
            review.append('unrecognized_jpeg_suffix')
        return '_'.join(ints + [new_suffix]) + ext, reasons, review

    m = ACQUISITION_IMAGE_PATTERN.fullmatch(stem)
    if not m:
        return filename, reasons, ['unrecognized_acquisition_filename']
    g = m.groupdict()
    if (int(g['center_x']) != int(observation['center_x'])
            or int(g['center_y']) != int(observation['center_y'])):
        return filename, reasons, ['source_coordinate_evidence_disagrees']
    label = g['filename_ship_type']
    if FORMATTED_LABELS.get(label, label) != row['filename_ship_type']:
        return filename, reasons, ['source_class_evidence_disagrees']
    if label in SPACE_LABELS:
        label = label.replace(' ', '_'); reasons.append('class_whitespace_to_underscore')
    elif any(c.isspace() for c in label):
        review.append('unrecognized_class_whitespace')
    suffix = g['filename_polarization']
    if rep in VISUAL:
        if suffix:
            if suffix.upper() != pol:
                review.append('explicit_polarization_disagrees')
            elif suffix != pol:
                suffix = pol; reasons.append('uppercase_polarization')
        elif SINGLE_POL.get(code) == pol and pol in POLARIZATIONS:
            suffix = pol; reasons.append('add_verified_single_polarization')
        else:
            review.append('unresolved_visual_polarization')
    elif rep in ('Patch','Patch_Cal'):
        if suffix is not None:
            review.append('unexpected_numeric_polarization_suffix')
    else:
        review.append('unknown_image_representation')
    prefix = g['visual_prefix'] or ''
    if bool(prefix) != (rep == 'Patch_Uint8'):
        review.append('unexpected_visual_prefix')
    candidate = f"{prefix}{label}_x{g['center_x']}_y{g['center_y']}"
    return candidate + (f'_{suffix}' if suffix else '') + ext, reasons, review


def plan_filenames(inventory, images, observations, xml_audit, documentation, occupied_paths=()):
    """One audit row per inventoried file; no source filesystem mutation.

    Image/observation associations and source hashes come from validated ETL
    tables. All paths, including unchanged destinations, participate in the
    portable collision check. Occupied paths can also include directories.
    """
    files = indexed(inventory, ('dataset','relative_path'), 'inventory')
    im = indexed(images, ('dataset','relative_path'), 'compiled images')
    obs = indexed(observations, ('observation_id',), 'compiled observations')
    xml = indexed(xml_audit, ('dataset','relative_path'), 'XML audit')
    docs = indexed(documentation, ('dataset','relative_path'), 'documentation audit')
    if set(im) | set(xml) | set(docs) != set(files) or len(im)+len(xml)+len(docs) != len(files):
        raise ValueError('ETL image/XML/documentation populations do not exactly cover inventory')
    image_ids = indexed(images, ('image_id',), 'image IDs')
    variants = defaultdict(set)
    for r in im.values():
        if r['image_representation'] != 'Standalone_Uint8':
            variants[r['observation_id']].add(r['filename_ship_type'])
    rows = []
    for k,f in progress(sorted(files.items()),desc="Planning filenames"):
        ds, rel = k; path = PurePosixPath(rel)
        if path.is_absolute() or '..' in path.parts or '\\' in rel or path.name != f['filename']:
            raise ValueError(f'Unsafe or inconsistent inventory path: {rel}')
        row = dict(dataset=ds, original_relative_path=rel, proposed_relative_path=rel,
                   original_filename=path.name, proposed_filename=path.name,
                   size_bytes=int(f['size_bytes']), sha256='', file_kind='',
                   observation_id='', xml_record_id='', scene_id='', representation='',
                   original_image_id='', proposed_image_id='', original_source_image_id='',
                   proposed_source_image_id='', resolved_polarization='', polarization_source='',
                   polarization_code='', content_status='', filename_class='', patch_class='',
                   ais_class='', mt_class='', observed_class_variants='',
                   center_x='', center_y='', sar_manual_length_m='', ais_length_m='',
                   ais_width_m='', mt_length_overall_m='', mt_breadth_extreme_m='',
                   reasons='', review_reasons='', status='unchanged')
        reasons, review = [], []
        candidate = path.name
        if k in im:
            r = im[k]; o = obs[(r['observation_id'],)]
            if r['xml_record_id'] != o['xml_record_id'] or r['scene_id'] != o['scene_id']:
                raise ValueError(f'Compiled metadata link mismatch: {rel}')
            if r['image_id'] != image_id(ds, rel) or r['file_status'] != 'ok':
                raise ValueError(f'Image ID/hash audit mismatch: {rel}')
            if (r['source_image_id'],) not in image_ids:
                raise ValueError(f'Missing source image ID: {rel}')
            source = image_ids[(r['source_image_id'],)]
            if source['observation_id'] != r['observation_id'] or scalar(source.get('resolved_polarization')) != scalar(r.get('resolved_polarization')):
                raise ValueError(f'Source image association mismatch: {rel}')
            candidate,reasons,review = propose_image(r,o)
            labels = sorted(variants[r['observation_id']])
            if len(labels)>1:
                review.append('cross_representation_class_variation_preserve_labels')
            row.update(file_kind='image',sha256=r['file_sha256'],observation_id=r['observation_id'],
                       xml_record_id=r['xml_record_id'],scene_id=r['scene_id'],representation=r['image_representation'],
                       original_image_id=r['image_id'],original_source_image_id=r['source_image_id'],
                       resolved_polarization=scalar(r.get('resolved_polarization')),
                       polarization_source=scalar(r.get('resolved_polarization_source')),
                       polarization_code=scalar(r.get('polarization_code')),content_status=scalar(r.get('content_status')),
                       filename_class=r['filename_ship_type'],patch_class=scalar(o.get('patch_filename_ship_type')),
                       ais_class=scalar(o.get('ais_ship_type_group')),mt_class=scalar(o.get('mt_elaborated_type')),
                       observed_class_variants=json.dumps(labels,ensure_ascii=False),
                       **{c:scalar(o.get(c)) for c in ('center_x','center_y','sar_manual_length_m','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m')})
        elif k in xml:
            r = xml[k]; row.update(file_kind='xml',sha256=r['source_sha256'],scene_id=r['scene_id'])
            if r['parse_status']!='success':
                raise ValueError(f'XML still requires repair: {rel}; run bugfix script first')
            if r['xml_role']=='acquisition':
                if path.name != 'Metadata.xml':
                    candidate='Metadata.xml'; reasons.append('canonical_acquisition_xml_name')
            elif r['xml_role']=='ship':
                if path.name!='Ship.xml': review.append('unexpected_ship_xml_name')
            else:
                review.append('unrecognized_xml_role')
        else:
            row.update(file_kind='documentation',sha256=docs[k]['sha256'])
        if not isinstance(row['sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',row['sha256']):
            raise ValueError(f'Missing verified hash: {rel}')
        proposed=path.with_name(candidate).as_posix()
        row.update(proposed_filename=candidate,proposed_relative_path=proposed,
                   reasons=';'.join(reasons),review_reasons=';'.join(review),
                   status='review' if review else ('proposed' if proposed!=rel else 'unchanged'))
        rows.append(row)
    # Never silently approve a collision, including against another source
    # that also has a proposal. Case-only changes of the same file are allowed.
    existing=defaultdict(set); destinations=defaultdict(list)
    for ds,rel in [*files, *occupied_paths]:
        existing[path_key(ds,rel)].add((ds,rel))
    for r in rows:
        destinations[path_key(r['dataset'],r['proposed_relative_path'])].append(r)
    for r in rows:
        k0=(r['dataset'],r['original_relative_path']); dst=path_key(r['dataset'],r['proposed_relative_path'])
        if len(destinations[dst])>1 or existing[dst]-{k0}:
            r['status']='blocked'; r['review_reasons']=';'.join(filter(None,[r['review_reasons'],'portable_path_collision']))
        if r['original_image_id']:
            r['proposed_image_id']=image_id(r['dataset'],r['proposed_relative_path'])
    new_ids={r['original_image_id']:r['proposed_image_id'] for r in rows if r['original_image_id']}
    for r in rows:
        if r['original_source_image_id']:
            r['proposed_source_image_id']=new_ids[r['original_source_image_id']]
    return pd.DataFrame(rows)
