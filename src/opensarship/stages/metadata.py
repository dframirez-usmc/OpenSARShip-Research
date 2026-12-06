"""Migrated research stage: metadata.

Internal batch module; invoke via opensarship pipeline API, not direct import.
Source: OpenSARShip_Phase_04_Metadata_Extraction_and_Normalization(1).ipynb.
"""
from opensarship.storage import read_checkpoint, write_checkpoint

# Original notebook cell 2
from pathlib import Path, PurePosixPath
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib, json, re, math, unicodedata
import xml.etree.ElementTree as ET
import pandas as pd
from opensarship.runtime import display, log as print, progress, timed_operation

PHASE2_CHECKPOINT_FILE = _run_config.checkpoint(2)

def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            digest.update(chunk)
    return digest.hexdigest()

phase2 = read_checkpoint(PHASE2_CHECKPOINT_FILE, compression='gzip')
assert phase2['phase'] == 2
configuration = phase2['configuration']
CODE_ROOT = Path(configuration['code_root'])
DATA_ROOT = Path(configuration['data_root'])
OUTPUT_ROOT = Path(configuration['output_root'])
DATASET_PATHS = {k: Path(v) for k,v in configuration['dataset_paths'].items()}
PHASE3_CHECKPOINT_FILE = OUTPUT_ROOT / 'xml_audit' / 'opensarship_xml_audit.json.gz'
phase3 = read_checkpoint(PHASE3_CHECKPOINT_FILE, compression='gzip')
assert phase3['phase'] == 3 and phase3['checkpoint_version'] == '1.1', 'Use the revised XML audit v2 checkpoint.'
assert phase3['phase2_sha256'] == sha256_file(PHASE2_CHECKPOINT_FILE), 'inventory checkpoint differs from the parent of XML audit.'
assert phase3['dataframes']['df_phase3_readiness']['flag_matches_target'].all(), 'XML audit readiness failed.'
for checkpoint in (phase2, phase3):
    for name, frame in checkpoint['dataframes'].items():
        globals()[name] = frame
# Keep inventory scene data intact; build an enriched copy later.
df_scenes_phase2 = df_scenes.copy()
assert df_scenes_phase2.scene_id.is_unique and df_observations.observation_id.is_unique
assert df_xml_parse_audit.parse_status.isin(['success','repaired']).all()
assert not df_xml_parse_audit.duplicated(['dataset','relative_path']).any()
PHASE4_OUTPUT_ROOT = OUTPUT_ROOT / 'metadata'
PHASE4_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
print('inventory and XML audit restored; checkpoint lineage verified.')
print(f'Products: {len(df_scenes_phase2):,}; observations: {len(df_observations):,}; audited XMLs: {len(df_xml_parse_audit):,}')

# Original notebook cell 4
from opensarship.xml import local_tag, direct_children, SHIP_SCALAR_FIELDS, TEXT_FIELDS, STRUCTURAL_FIELDS, LEAF_LINE, ENTITY_PATTERN, MAX_REPAIR_PASSES, xml_char_allowed, error_context, ship_tag_counts, repair_leaf_line, parse_xml_bytes


def classify_xml(root):
    if root is None:
        return "unreadable"
    if local_tag(root.tag) == "ShipList":
        return "ship"
    if local_tag(root.tag) == "Metadata" and direct_children(root, "Abstracted_Metadata"):
        return "acquisition"
    return "unknown"


# Regression tests: exact previous defect, chained defects, entity preservation,
# illegal control/UTF-8 bytes, and rejection of damaged numeric/structural XML.
assert parse_xml_bytes(b"<ShipList><ship></ship></ShipList>")[1]["parse_status"] == "success"
assert parse_xml_bytes(b"<ShipList><ship></ship><\\ShipList>")[1]["parse_status"] == "repaired"
assert parse_xml_bytes(b"<ShipList><ship></ShipList>")[0] is None
fixture = (b'<?xml version="1.0" encoding="UTF-8"?>\r\n<ShipList>\r\n<ship>\r\n'
           b'<AISShipInformation>\r\n<Name>A & B &amp; C < D</Name>\r\n'
           b'<Callsign>AB\x01\xff</Callsign>\r\n</AISShipInformation>\r\n</ship>\r\n<\\ShipList>')
root, audit = parse_xml_bytes(fixture)
assert audit["parse_status"] == "repaired" and audit["repair_event_count"] == 3
assert root.find("ship/AISShipInformation/Name").text == "A & B & C < D"
assert root.find("ship/AISShipInformation/Callsign").text == "AB\ufffd\ufffd"
assert audit["lossy_replacement_count"] == 2 and audit["flag_repair_ship_counts_match"]
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Length>1\x012</Length>\n</ship>\n</ShipList>")[0] is None
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Name>A & B</Name>\n</ship>\n</ShipList>")[1]["parse_status"] == "repaired"
assert parse_xml_bytes(b"<ShipList>\n<ship>\n<Name>&#0; &notdefined;</Name>\n</ship>\n</ShipList>")[0].find("ship/Name").text == "&#0; &notdefined;"
assert parse_xml_bytes(b"<Metadata>\n<Name>A & B</Name>\n</Metadata>")[0] is None
print("XML parser regression tests passed.")


XML_ROOTS = {}
replay_rows = []
for row in progress(df_xml_parse_audit.itertuples(index=False), total=len(df_xml_parse_audit), desc="Replaying audited XML"):
    key = (row.dataset, row.relative_path)
    parts = PurePosixPath(str(row.relative_path).replace('\\','/'))
    assert not parts.is_absolute() and '..' not in parts.parts
    path = DATASET_PATHS[row.dataset].joinpath(*parts.parts)
    rec = dict(dataset=row.dataset, scene_id=row.scene_id, relative_path=row.relative_path,
               xml_role=row.xml_role, source_hash_match=False, parsed_hash_match=False,
               status_match=False, role_match=False, repair_events_match=False, error=None)
    try:
        raw = path.read_bytes()
        rec['source_hash_match'] = hashlib.sha256(raw).hexdigest() == row.source_sha256
        root, audit = parse_xml_bytes(raw)
        rec['parsed_hash_match'] = root is not None and audit['parsed_sha256'] == row.parsed_sha256
        rec['status_match'] = audit['parse_status'] == row.parse_status
        rec['role_match'] = classify_xml(root) == row.xml_role
        rec['repair_events_match'] = json.loads(audit['repair_events_json']) == json.loads(row.repair_events_json)
        if all(rec[k] for k in ['source_hash_match','parsed_hash_match','status_match','role_match','repair_events_match']):
            XML_ROOTS[key] = root
    except Exception as exc:
        rec['error'] = str(exc)
    replay_rows.append(rec)
df_xml_replay_audit = pd.DataFrame(replay_rows)
df_xml_replay_audit['flag_replay_valid'] = df_xml_replay_audit[['source_hash_match','parsed_hash_match','status_match','role_match','repair_events_match']].all(axis=1)
display(df_xml_replay_audit.loc[~df_xml_replay_audit.flag_replay_valid])
print(f'Exact audited XML replays: {len(XML_ROOTS):,} / {len(df_xml_parse_audit):,}')
assert df_xml_replay_audit.flag_replay_valid.all(), 'Source or parser differs from validated XML audit; inspect replay audit.'

# Original notebook cell 6
def leaf_values(node, prefix=''):
    """Collect all leaf text, preserving repeats and original field paths."""
    out = defaultdict(list)
    for child in node:
        path = f'{prefix}/{local_tag(child.tag)}' if prefix else local_tag(child.tag)
        if len(child):
            for k, values in leaf_values(child, path).items(): out[k].extend(values)
        else: out[path].append(child.text)
    return dict(out)

def one_leaf(fields, paths):
    present = [(p, fields[p]) for p in paths if p in fields]
    if not present: return None, 'absent'
    if len(present) > 1: return None, 'alias_conflict'
    values = present[0][1]
    if len(values) != 1: return None, 'repeated'
    return values[0], 'present'

raw_records = []
ship_fields_by_record = []
for file in df_xml_parse_audit.loc[df_xml_parse_audit.xml_role.eq('ship')].itertuples(index=False):
    root = XML_ROOTS[(file.dataset, file.relative_path)]
    for ordinal, ship in enumerate(direct_children(root, 'ship')):
        fields = leaf_values(ship)
        rec = dict(dataset=file.dataset, scene_id=file.scene_id, product_type=file.product_type,
                   xml_relative_path=file.relative_path, xml_record_ordinal=ordinal,
                   xml_record_id=f'{file.dataset}|{file.scene_id}|{ordinal}',
                   xml_source_sha256=file.source_sha256, xml_parsed_sha256=file.parsed_sha256,
                   xml_parse_status=file.parse_status, flag_xml_file_repaired=bool(file.xml_repaired),
                   flag_xml_file_requires_review=bool(file.flag_repair_requires_field_review),
                   raw_fields_json=json.dumps(fields, ensure_ascii=False),
                   parsed_ship_xml=ET.tostring(ship,encoding='unicode'))
        raw_records.append(rec)
        ship_fields_by_record.append(fields)
df_ship_raw = pd.DataFrame(raw_records)
assert df_ship_raw.xml_record_id.is_unique
all_ship_paths = sorted({path for fields in ship_fields_by_record for path in fields})
# Wide raw strings for convenient exploration; JSON retains repeats and null-vs-absent.
raw_wide = pd.DataFrame({f'raw_{path.replace("/","__")}': [one_leaf(fields,[path])[0] for fields in ship_fields_by_record] for path in all_ship_paths},dtype='string')
df_ship_raw = pd.concat([df_ship_raw,raw_wide],axis=1)
print(f'Raw ship records: {len(df_ship_raw):,}; distinct raw paths: {len(all_ship_paths)}')
display(df_ship_raw.groupby(['dataset','product_type']).size().to_frame('records'))

# Original notebook cell 8
RULES = []
def add(group, field, name, kind='float', unit='', lower=None, upper=None, aliases=(), note=''):
    RULES.append(dict(paths=[f'{group}/{f}' for f in (field,*aliases)], name=name, kind=kind, unit=unit, lower=lower, upper=upper, note=note))
S='SARShipInformation'; A='AISShipInformation'; M='MarineTrafficInformation'; E='MatchInformation'; N='ChipNoise'
add(S,'Time_UTC','sar_datetime_utc','sar_time','UTC')
for field,name in [('Head_x','sar_head_x'),('Head_y','sar_head_y'),('Tail_x','sar_tail_x'),('Tail_y','sar_tail_y'),('UpperLeft_x','sar_upper_left_x'),('UpperLeft_y','sar_upper_left_y'),('LowerRight_x','sar_lower_right_x'),('LowerRight_y','sar_lower_right_y'),('Center_x','center_x'),('Center_y','center_y')]:
    add(S,field,name,'int','pixel')
add(S,'Center_longitude','sar_longitude',unit='deg',lower=-180,upper=180)
add(S,'Center_latitude','sar_latitude',unit='deg',lower=-90,upper=90)
add(S,'Manual_Length','sar_manual_length_m','positive','m')
add(S,'North_Direction','sar_north_direction_deg',unit='deg',lower=0,upper=360)
add(S,'Chip_Direction','sar_chip_direction_deg',unit='deg',lower=-180,upper=180)
add(S,'Incidence','sar_incidence_angle_deg',unit='deg',lower=0,upper=90)
add(S,'Elevation','sar_elevation_angle_deg',unit='deg',lower=-90,upper=90)
add(S,'Slant_Range_Time','sar_slant_range_time_raw',aliases=('SlantRangeTime',),note='Unit unresolved; no conversion')
add(A,'Time','ais_datetime_utc','epoch','UTC',note='Candidate Unix seconds; audit temporal offsets')
add(A,'MMSI','ais_mmsi','mmsi')
add(A,'Nav_Status','ais_navigation_status_code','int',lower=0,upper=15)
add(A,'Rot','ais_rate_of_turn_raw',note='No conversion; encoding unresolved')
add(A,'Sog','ais_speed_over_ground_raw',lower=0,upper=1023,unit='0.1 knot')
add(A,'Pos_Acc','ais_position_accuracy_code','int',lower=0,upper=1)
for f,n,l,u in [('Longitude','ais_longitude',-180,180),('Latitude','ais_latitude',-90,90),('Projected_Longitude','ais_projected_longitude',-180,180),('Projected_Latitude','ais_projected_latitude',-90,90)]: add(A,f,n,unit='deg',lower=l,upper=u)
add(A,'Cog','ais_course_over_ground_raw',lower=0,upper=3600,unit='0.1 deg')
add(A,'True_Head','ais_true_heading_raw',lower=0,upper=511,unit='deg')
add(A,'Name','ais_vessel_name','text')
add(A,'Ship_Type','ais_ship_type_code','int',lower=0,upper=99)
add(A,'IMO','ais_imo','imo')
add(A,'Callsign','ais_callsign','text')
add(A,'Length','ais_length_m','positive','m')
add(A,'Width','ais_width_m','positive','m')
add(A,'Draught','ais_draught_raw',note='Original scale retained; investigate outliers')
add(A,'Msgid','ais_message_id','int')
add(E,'Length_error','match_length_error_m',unit='m',lower=0)
add(E,'Length_error_rate','match_length_error_rate',lower=0)
add(E,'Distance_error','match_distance_error_m',unit='m',lower=0)
add(M,'Length_overall','mt_length_overall_m','positive','m')
add(M,'Breadth_extreme','mt_breadth_extreme_m','positive','m')
add(M,'Elaborated_type','mt_elaborated_type','text')
add(M,'Gross_tonnage','mt_gross_tonnage','positive',note='Not mass')
add(M,'Deadweight','mt_deadweight_t','positive','t')
add(M,'Flag','mt_flag','text')
add(M,'Year_built','mt_year_built','int',lower=1800,upper=2026,note='Broad screening bound; compare acquisition year later')
for f,n in [('Interference','noise_interference'),('Port','noise_port'),('Multi_ship','noise_multi_ship')]: add(N,f,n,'int',lower=0,upper=1)

# The source appendix lists 20–99. Codes 0–19 are kept as explicit unknown/unmapped values.
AIS_TYPES = {30:'Fishing',31:'Towing',32:'Towing',33:'Dredging or underwater ops',34:'Diving ops',35:'Military Ops',36:'Sailing',37:'Pleasure Craft',38:'Reserved',39:'Reserved',50:'Pilot Vessel',51:'Search and Rescue vessel',52:'Tug',53:'Port Tender',54:'Anti-pollution equipment',55:'Law Enforcement',56:'Spare - Local Vessel',57:'Spare - Local Vessel',58:'Medical Transport',59:'Ship according to RR Resolution No. 18'}
for lo,hi,label in [(20,29,'Wing in ground'),(40,49,'High speed craft'),(60,69,'Passenger'),(70,79,'Cargo'),(80,89,'Tanker'),(90,99,'Other Type')]:
    AIS_TYPES.update({i:label for i in range(lo,hi+1)})
NAV_TYPES = {0:'Under Way',1:'At Anchor',2:'Not Under Command',3:'Restricted Maneuverability',4:'Constrained by her draught',5:'Moored',6:'Aground',7:'Engaged in Fishing',8:'Under Way Sailing'}
def ais_code_description(code):
    if code not in AIS_TYPES: return 'Unknown' if code == 0 else 'Not documented in ReadMe appendix'
    label = AIS_TYPES[code]
    if code == 32: return 'Towing: length exceeds 200m or breadth exceeds 25m'
    if code in range(20,30) or code in range(40,50) or code >= 60:
        suffix=code%10
        detail = 'all ships of this type' if suffix==0 else ('Hazardous category '+ 'ABCD'[suffix-1] if 1<=suffix<=4 else ('No additional information' if suffix==9 and code>=40 else 'Reserved for future use'))
        return f'{label}, {detail}'
    return label

df_ais_type_mapping = pd.DataFrame([dict(ais_ship_type_code=i,ais_ship_type_group=AIS_TYPES.get(i,'Unknown' if i==0 else 'Unmapped'),ais_ship_type_description=ais_code_description(i)) for i in range(100)])
MISSING_TOKENS = {'na','n/a','nan','none','null','unspecified','-','--','n.a.','unknown'}
def normalize_value(raw, state, rule):
    if state != 'present': return None,state
    if raw is None or not str(raw).strip(): return None,'empty'
    s = str(raw).strip(); kind=rule['kind']
    if s.casefold() in MISSING_TOKENS: return None,'missing_token'
    if kind == 'text':
        if rule['name']=='ais_callsign' and s in ('\ufffd\ufffd \ufffd\ufffd', '\uff0d \uff0d'): return None,'repaired_placeholder'
        if '\ufffd' in s: return None,'replacement_character'
        if rule['name'] in ('ais_vessel_name','ais_callsign') and all(c in '-－@ ' for c in s): return None,'missing_token'
        return s,'valid'
    if kind in ('mmsi','imo'):
        width=9 if kind=='mmsi' else 7
        if re.fullmatch(r'0+',s): return None,'zero_placeholder'
        if not re.fullmatch(rf'[0-9]{{{width}}}',s): return None,'invalid_identifier'
        return s,'valid'
    if kind=='sar_time':
        try: return pd.Timestamp(datetime.strptime(s,'%Y/%m/%d.%H:%M:%S'),tz='UTC'),'valid'
        except (ValueError,OverflowError): return None,'invalid_time'
    try: d=Decimal(s)
    except InvalidOperation: return None,'invalid_numeric'
    if not d.is_finite(): return None,'nonfinite'
    if kind in ('int','epoch') and d != d.to_integral_value(): return None,'noninteger'
    if kind=='epoch':
        if not Decimal('631152000') <= d <= Decimal('1893456000'): return None,'epoch_out_of_range'
        return pd.to_datetime(int(d),unit='s',utc=True),'valid'
    if kind=='positive' and d<=0: return None,'nonpositive'
    if (rule['lower'] is not None and d<rule['lower']) or (rule['upper'] is not None and d>rule['upper']): return None,'out_of_range'
    if kind=='int':
        if not -(2**63)<=d<2**63: return None,'integer_overflow'
        return int(d),'valid'
    try: f=float(d)
    except (OverflowError,ValueError): return None,'numeric_overflow'
    return (f,'valid') if math.isfinite(f) else (None,'numeric_overflow')

# Unit and missing-policy regression checks.
rule_by_name={r['name']:r for r in RULES}
assert normalize_value('0','present',rule_by_name['ais_length_m'])==(None,'nonpositive')
assert normalize_value('0','present',rule_by_name['noise_interference'])==(0,'valid')
assert normalize_value(None,'absent',rule_by_name['noise_interference'])==(None,'absent')
assert normalize_value('Inf','present',rule_by_name['match_length_error_rate'])==(None,'nonfinite')
assert normalize_value('000123456','present',rule_by_name['ais_mmsi'])==('000123456','valid')
assert normalize_value('�� ��','present',rule_by_name['ais_callsign'])==(None,'repaired_placeholder')
assert normalize_value('－ －','present',rule_by_name['ais_callsign'])==(None,'repaired_placeholder')
assert AIS_TYPES[70]=='Cargo' and AIS_TYPES[84]=='Tanker' and AIS_TYPES[33]=='Dredging or underwater ops'
df_ship_normalization_rules=pd.DataFrame([{**r,'paths':json.dumps(r['paths'])} for r in RULES])
print(f'Ship normalization rules: {len(RULES)}; original fields covered: {len({p for r in RULES for p in r["paths"]})}')

# Original notebook cell 10
base_columns=['dataset','scene_id','product_type','xml_relative_path','xml_record_ordinal','xml_record_id','xml_source_sha256','xml_parsed_sha256','xml_parse_status','flag_xml_file_repaired','flag_xml_file_requires_review']
normalized={}; status_cols={}
for rule in RULES:
    pairs=[normalize_value(*one_leaf(fields,rule['paths']),rule) for fields in ship_fields_by_record]
    vals,states=zip(*pairs)
    kind=rule['kind']; name=rule['name']
    dtype='Int64' if kind=='int' else 'string' if kind in ('text','mmsi','imo') else 'datetime64[ns, UTC]' if kind in ('sar_time','epoch') else 'Float64'
    normalized[name]=pd.Series(vals,dtype=dtype)
    status_cols[f'status_{name}']=pd.Series(states,dtype='string')
df_ships=pd.concat([df_ship_raw[base_columns].copy(),pd.DataFrame(normalized),pd.DataFrame(status_cols)],axis=1)
# Only valid coordinate keys receive an observation identifier.
valid_coord=df_ships[['center_x','center_y']].notna().all(axis=1)
df_ships['observation_id']=(df_ships.scene_id.astype('string')+'_x'+df_ships.center_x.astype('string')+'_y'+df_ships.center_y.astype('string')).where(valid_coord,pd.NA)
df_ships['ais_ship_type_group']=df_ships.ais_ship_type_code.map(AIS_TYPES).astype('string')
df_ships.loc[df_ships.ais_ship_type_code.eq(0).fillna(False),'ais_ship_type_group']='Unknown'
df_ships.loc[df_ships.ais_ship_type_code.notna() & df_ships.ais_ship_type_group.isna(),'ais_ship_type_group']='Unmapped'
df_ships['ais_ship_type_description']=df_ships.ais_ship_type_code.map(df_ais_type_mapping.set_index('ais_ship_type_code').ais_ship_type_description).astype('string')
df_ships['ais_navigation_status_description']=df_ships.ais_navigation_status_code.map(NAV_TYPES).astype('string')
df_ships['ais_speed_over_ground_knots']=(df_ships.ais_speed_over_ground_raw/10).where(df_ships.ais_speed_over_ground_raw.lt(1023))
df_ships['ais_course_over_ground_deg']=(df_ships.ais_course_over_ground_raw/10).where(df_ships.ais_course_over_ground_raw.lt(3600))
df_ships['ais_true_heading_deg']=df_ships.ais_true_heading_raw.where(df_ships.ais_true_heading_raw.lt(360))
# Preserve original text in raw table and flag any text damage by record.
df_ships['flag_record_replacement_character']=[any(isinstance(v,str) and '\ufffd' in v for values in fields.values() for v in values) for fields in ship_fields_by_record]
df_ships['flag_callsign_repaired_placeholder']=df_ships.status_ais_callsign.eq('repaired_placeholder')
df_ships['flag_ais_geometry_available']=df_ships[['ais_length_m','ais_width_m']].notna().all(axis=1)
df_ships['flag_mt_geometry_available']=df_ships[['mt_length_overall_m','mt_breadth_extreme_m']].notna().all(axis=1)
df_ships['flag_ais_width_gt_length']=df_ships.ais_width_m.gt(df_ships.ais_length_m).astype('boolean')
df_ships['flag_mt_width_gt_length']=df_ships.mt_breadth_extreme_m.gt(df_ships.mt_length_overall_m).astype('boolean')
df_ships['derived_ais_aspect_ratio']=df_ships.ais_length_m/df_ships.ais_width_m
df_ships['derived_mt_aspect_ratio']=df_ships.mt_length_overall_m/df_ships.mt_breadth_extreme_m
df_ships['derived_ais_mt_length_difference_m']=df_ships.ais_length_m-df_ships.mt_length_overall_m
df_ships['derived_ais_mt_width_difference_m']=df_ships.ais_width_m-df_ships.mt_breadth_extreme_m
df_ships['derived_manual_ais_length_abs_error_m']=(df_ships.sar_manual_length_m-df_ships.ais_length_m).abs()
df_ships['derived_manual_ais_length_error_rate']=df_ships.derived_manual_ais_length_abs_error_m/df_ships.ais_length_m
# Coordinate extents, not decoded image dimensions.
df_ships['derived_expected_chip_side_extent_px']=4*pd.concat([(df_ships.sar_head_x-df_ships.sar_tail_x).abs(),(df_ships.sar_head_y-df_ships.sar_tail_y).abs()],axis=1).max(axis=1,skipna=False).astype('Int64')
df_ships['derived_xml_chip_width_extent_px']=(df_ships.sar_upper_left_x-df_ships.sar_lower_right_x).abs()
df_ships['derived_xml_chip_height_extent_px']=(df_ships.sar_upper_left_y-df_ships.sar_lower_right_y).abs()
df_ships['flag_documented_chip_extent_match']=df_ships.derived_expected_chip_side_extent_px.eq(df_ships.derived_xml_chip_width_extent_px)&df_ships.derived_expected_chip_side_extent_px.eq(df_ships.derived_xml_chip_height_extent_px)
df_ships['derived_ais_sar_time_offset_sec']=(df_ships.ais_datetime_utc-df_ships.sar_datetime_utc).dt.total_seconds()
# Long summary of all field statuses, not a long per-record table.
quality=[]
for (dataset,product),group in df_ships.groupby(['dataset','product_type']):
    for rule in RULES:
        for status,count in group['status_'+rule['name']].value_counts(dropna=False).items():
            quality.append(dict(dataset=dataset,product_type=product,field=rule['name'],status=status,count=int(count),total_records=len(group),percentage=100*count/len(group)))
df_ship_field_quality=pd.DataFrame(quality)
covered={p for r in RULES for p in r['paths']}
df_unmapped_ship_fields=pd.DataFrame([dict(xml_field_path=path,records_present=sum(path in f for f in ship_fields_by_record)) for path in all_ship_paths if path not in covered],columns=['xml_field_path','records_present'])
print(f'Normalized ship records: {len(df_ships):,}; distinct observation IDs: {df_ships.observation_id.nunique():,}')
print(f'Exact repaired callsign placeholders: {df_ships.flag_callsign_repaired_placeholder.sum():,}')
display(df_unmapped_ship_fields)
display(df_ships[['dataset','observation_id','ais_ship_type_group','mt_elaborated_type','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m']].head())

# Original notebook cell 12
acq_rows=[]; nested_rows=[]
for file in df_xml_parse_audit.loc[df_xml_parse_audit.xml_role.eq('acquisition')].itertuples(index=False):
    root=XML_ROOTS[(file.dataset,file.relative_path)]
    base=dict(dataset=file.dataset,scene_id=file.scene_id,product_type=file.product_type,relative_path=file.relative_path)
    for bi,block in enumerate(direct_children(root,'Abstracted_Metadata')):
        for ai,child in enumerate(block):
            if local_tag(child.tag)=='attrib':
                acq_rows.append(dict(base,block_index=bi,attrib_index=ai,attribute_name=child.get('name'),raw_value=child.get('value'),declared_type=child.get('type'),declared_unit=child.get('unit'),description=child.get('desc'),element_attributes_json=json.dumps(child.attrib,ensure_ascii=False)))
    # Complete parsed acquisition XML, including all nested branches.
    nested_rows.append(dict(base,xml_source_sha256=file.source_sha256,xml_parsed_sha256=file.parsed_sha256,parsed_acquisition_xml=ET.tostring(root,encoding='unicode')))
df_acquisition_raw=pd.DataFrame(acq_rows)
df_acquisition_xml=pd.DataFrame(nested_rows)
# Compare the extracted scalar inventory with the validated XML audit checkpoint.
scalar_keys=['dataset','scene_id','relative_path','block_index','attrib_index']
phase3_scalar=df_acquisition_scalar_inventory.copy()
pd.testing.assert_frame_equal(df_acquisition_raw.sort_values(scalar_keys).reset_index(drop=True)[phase3_scalar.columns],phase3_scalar.sort_values(scalar_keys).reset_index(drop=True),check_dtype=False,check_exact=True)
FILL_99999={'incidence_near','incidence_far','lat_pixel_res','lon_pixel_res','ref_inc_angle','ref_slant_range','ref_slant_range_exp','rescaling_factor','avg_scene_height'}
def type_acq(row):
    raw=row.raw_value; typ=str(row.declared_type); name=row.attribute_name
    if raw is None or not str(raw).strip(): return None,'empty'
    s=str(raw).strip()
    if s.casefold() in MISSING_TOKENS: return None,'missing_token'
    if typ=='41': return s,'valid'
    if typ=='51':
        m=re.fullmatch(r'(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?)',s)
        months={month:i for i,month in enumerate('JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split(),1)}
        if not m or m[2].upper() not in months: return None,'invalid_time'
        try: return pd.Timestamp(f'{m[3]}-{months[m[2].upper()]:02d}-{int(m[1]):02d}T{m[4]}',tz='UTC'),'valid'
        except (ValueError,OverflowError): return None,'invalid_time'
    if typ not in {'12','22','20','31'}: return None,'unmapped_declared_type'
    try: d=Decimal(s)
    except InvalidOperation: return None,'invalid_numeric'
    if not d.is_finite(): return None,'nonfinite'
    if name in FILL_99999 and d==99999: return None,'sentinel_99999'
    kind='int' if typ in {'12','22','20'} else 'float'
    return normalize_value(s,'present',dict(kind=kind,name=name,lower=0 if typ=='20' else None,upper=1 if typ=='20' else None))

pairs=[type_acq(row) for row in df_acquisition_raw.itertuples(index=False)]
df_acquisition_typed=df_acquisition_raw.copy()
# Separate typed columns avoid mixing timestamps, strings and numeric values.
df_acquisition_typed['typed_integer']=pd.Series([v if isinstance(v,int) else None for v,s in pairs],dtype='Int64')
df_acquisition_typed['typed_float']=pd.Series([v if isinstance(v,float) else None for v,s in pairs],dtype='Float64')
df_acquisition_typed['typed_text']=pd.Series([v if isinstance(v,str) else None for v,s in pairs],dtype='string')
df_acquisition_typed['typed_datetime_utc']=pd.to_datetime([v if isinstance(v,pd.Timestamp) else None for v,s in pairs],utc=True)
df_acquisition_typed['normalization_status']=pd.Series([s for v,s in pairs],dtype='string')
# Named scene attributes with explicit unit checks; all other attributes remain in long inventory.
ACQ_RULES={
 'PRODUCT':('metadata_product_id','41',''), 'PRODUCT_TYPE':('metadata_product_type','41',''), 'MISSION':('metadata_mission','41',''), 'ACQUISITION_MODE':('metadata_acquisition_mode','41',''),
 'ABS_ORBIT':('metadata_absolute_orbit','12',''), 'REL_ORBIT':('metadata_relative_orbit','12',''), 'orbit_cycle':('metadata_orbit_cycle','12',''), 'data_take_id':('metadata_data_take_id_int','12',''), 'slice_num':('metadata_slice_num','12',''), 'NUM_SLICES':('metadata_num_slices','12',''),
 'PASS':('metadata_pass','41',''), 'SAMPLE_TYPE':('metadata_sample_type','41',''), 'Processing_system_identifier':('metadata_processing_system','41',''),
 'range_spacing':('range_pixel_spacing_m','31','m'), 'azimuth_spacing':('azimuth_pixel_spacing_m','31','m'), 'range_looks':('metadata_range_looks','31',''), 'azimuth_looks':('metadata_azimuth_looks','31',''),
 'radar_frequency':('metadata_radar_frequency_mhz','31','MHz'), 'range_bandwidth':('metadata_range_bandwidth_mhz','31','MHz'), 'azimuth_bandwidth':('metadata_azimuth_bandwidth_hz','31','Hz'), 'range_sampling_rate':('metadata_range_sampling_rate_mhz','31','MHz'), 'pulse_repetition_frequency':('metadata_prf_hz','31','Hz'),
 'num_output_lines':('metadata_raster_height_px','22','lines'), 'num_samples_per_line':('metadata_raster_width_px','22','samples'), 'srgr_flag':('metadata_srgr_flag','20','flag'), 'first_line_time':('metadata_first_line_utc','51','utc'), 'last_line_time':('metadata_last_line_utc','51','utc'), 'incidence_near':('metadata_incidence_near_deg','31','deg'), 'incidence_far':('metadata_incidence_far_deg','31','deg'),
 'slant_range_to_first_pixel':('metadata_slant_range_first_pixel_m','31','m'), 'line_time_interval':('metadata_line_time_interval_sec','31','s'),
 **{f'mds{i}_tx_rx_polar':(f'metadata_polarization_{i}','41','') for i in range(1,5)},
 **{f'{side}_{axis}':(f'metadata_{side}_{axis}_deg','31','deg') for side in ('first_near','first_far','last_near','last_far') for axis in ('lat','long')}
}
acq_records=[]
for (dataset,scene),group in df_acquisition_typed.groupby(['dataset','scene_id']):
    rec=dict(dataset=dataset,scene_id=scene)
    for attr,(name,typ,unit) in ACQ_RULES.items():
        rows=group.loc[group.attribute_name.eq(attr)]
        value=None
        if len(rows)==0: status='absent'
        elif len(rows)!=1: status='repeated'
        else:
            r=rows.iloc[0]
            if str(r.declared_type)!=typ: status='type_mismatch'
            elif (r.declared_unit if pd.notna(r.declared_unit) else None)!=unit: status='unit_mismatch'
            else:
                status=r.normalization_status
                col={'12':'typed_integer','22':'typed_integer','20':'typed_integer','31':'typed_float','41':'typed_text','51':'typed_datetime_utc'}[typ]
                value=r[col]
                if name in ('range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_raster_height_px','metadata_raster_width_px') and pd.notna(value) and value<=0: value=None; status='nonpositive'
        rec[name]=value; rec['status_'+name]=status
    acq_records.append(rec)
df_scene_metadata=pd.DataFrame(acq_records)
for attr,(name,typ,unit) in ACQ_RULES.items():
    dtype={'12':'Int64','22':'Int64','20':'Int64','31':'Float64','41':'string','51':'datetime64[ns, UTC]'}[typ]
    df_scene_metadata[name]=df_scene_metadata[name].astype(dtype)
    df_scene_metadata['status_'+name]=df_scene_metadata['status_'+name].astype('string')
df_acquisition_normalization_rules=pd.DataFrame([dict(attribute_name=attr,normalized_field=name,declared_type=typ,expected_unit=unit) for attr,(name,typ,unit) in ACQ_RULES.items()])
df_acquisition_field_quality=df_acquisition_typed.groupby(['dataset','product_type','attribute_name','normalization_status'],dropna=False).size().reset_index(name='count')
print(f'Acquisition metadata records: {len(df_scene_metadata):,}; scalar attributes: {len(df_acquisition_raw):,}')
display(df_scene_metadata[['dataset','scene_id','metadata_product_type','range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_sample_type','metadata_srgr_flag']].head())

# Original notebook cell 14
df_scenes=df_scenes_phase2.merge(df_scene_metadata,on=['dataset','scene_id'],how='left',validate='one_to_one',indicator='metadata_join_status')
df_scenes['flag_metadata_product_id_match']=df_scenes.metadata_product_id.eq(df_scenes.scene_id).fillna(False)
df_scenes['flag_metadata_product_type_match']=df_scenes.metadata_product_type.eq(df_scenes.product_type).fillna(False)
df_scenes['flag_metadata_absolute_orbit_match']=df_scenes.metadata_absolute_orbit.eq(df_scenes.absolute_orbit_int).fillna(False)
df_scenes['flag_metadata_data_take_match']=df_scenes.metadata_data_take_id_int.eq(df_scenes.data_take_id_int).fillna(False)
polcols=[f'metadata_polarization_{i}' for i in range(1,5)]
df_scenes['metadata_polarizations']=df_scenes[polcols].apply(lambda r:tuple(sorted({str(v).upper() for v in r if pd.notna(v) and str(v).upper() in {'VV','VH','HH','HV'}})),axis=1)
df_scenes['metadata_polarization_status']=[('unavailable' if not actual else 'match' if set(actual)==set(expected) else 'mismatch') for actual,expected in zip(df_scenes.metadata_polarizations,df_scenes.expected_polarizations)]
df_scenes['derived_native_sampling_ratio_azimuth_to_range']=df_scenes.azimuth_pixel_spacing_m/df_scenes.range_pixel_spacing_m
scene_diag_cols=['dataset','scene_id','product_type','metadata_join_status','flag_metadata_product_id_match','flag_metadata_product_type_match','flag_metadata_absolute_orbit_match','flag_metadata_data_take_match','metadata_polarization_status','range_pixel_spacing_m','azimuth_pixel_spacing_m','metadata_srgr_flag','metadata_sample_type']
df_scene_normalization_audit=df_scenes[scene_diag_cols].copy()
# Dimension availability and geometry are evaluated independently for each label source.
df_ship_quality_summary=df_ships.groupby(['dataset','product_type']).agg(records=('xml_record_id','size'),ais_length_available=('ais_length_m','count'),ais_width_available=('ais_width_m','count'),ais_both_available=('flag_ais_geometry_available','sum'),mt_length_available=('mt_length_overall_m','count'),mt_width_available=('mt_breadth_extreme_m','count'),mt_both_available=('flag_mt_geometry_available','sum'),manual_length_available=('sar_manual_length_m','count'),valid_mmsi_records=('ais_mmsi','count'),distinct_mmsi=('ais_mmsi','nunique'),valid_imo_records=('ais_imo','count'),distinct_imo=('ais_imo','nunique'),callsign_placeholders=('flag_callsign_repaired_placeholder','sum'),documented_extent_matches=('flag_documented_chip_extent_match','sum'),ais_width_gt_length=('flag_ais_width_gt_length','sum'),mt_width_gt_length=('flag_mt_width_gt_length','sum')).reset_index()
df_ship_class_summary=df_ships.groupby(['dataset','product_type','ais_ship_type_code','ais_ship_type_group'],dropna=False).size().reset_index(name='observation_count')
df_mt_class_summary=df_ships.groupby(['dataset','product_type','mt_elaborated_type'],dropna=False).size().reset_index(name='observation_count')
# Compare candidate integer semantics only, without final association.
assoc=df_uint8_associations.loc[df_uint8_associations.association_status.eq('supported_candidate'),['standalone_group_id','candidate_observation_id','filename_int_1','filename_int_2','filename_int_3','filename_int_4']].copy()
# Allow candidate association diagnostics only for unambiguous XML keys.
ship_unique=df_ships.loc[df_ships.observation_id.notna() & ~df_ships.observation_id.duplicated(keep=False)].copy()
compare_cols=['observation_id','center_x','center_y','ais_length_m','ais_width_m','mt_length_overall_m','mt_breadth_extreme_m','sar_manual_length_m','derived_xml_chip_width_extent_px','derived_xml_chip_height_extent_px']
df_uint8_metadata_comparison=assoc.merge(ship_unique[compare_cols],left_on='candidate_observation_id',right_on='observation_id',how='left',validate='many_to_one',indicator='metadata_match_status')
# Use raw AIS/MT dimensions too, so zero-placeholder matches are counted separately.
raw_dim_map={'raw_AISShipInformation__Length':'ais_length_raw_numeric','raw_AISShipInformation__Width':'ais_width_raw_numeric','raw_MarineTrafficInformation__Length_overall':'mt_length_raw_numeric','raw_MarineTrafficInformation__Breadth_extreme':'mt_width_raw_numeric'}
raw_dims=df_ship_raw[['xml_record_id',*raw_dim_map]].rename(columns=raw_dim_map)
for c in raw_dim_map.values(): raw_dims[c]=pd.to_numeric(raw_dims[c],errors='coerce').astype('Float64')
raw_dims=ship_unique[['observation_id','xml_record_id']].merge(raw_dims,on='xml_record_id',validate='one_to_one')
df_uint8_metadata_comparison=df_uint8_metadata_comparison.merge(raw_dims.drop(columns='xml_record_id'),on='observation_id',how='left',validate='many_to_one')
comparisons=[('filename_int_1','center_x'),('filename_int_2','center_y'),('filename_int_3','ais_length_raw_numeric'),('filename_int_4','ais_width_raw_numeric'),('filename_int_3','ais_length_m'),('filename_int_4','ais_width_m'),('filename_int_3','mt_length_raw_numeric'),('filename_int_4','mt_width_raw_numeric'),('filename_int_3','sar_manual_length_m'),('filename_int_3','derived_xml_chip_width_extent_px'),('filename_int_4','derived_xml_chip_height_extent_px')]
comparison_rows=[]
for left,right in comparisons:
    a=df_uint8_metadata_comparison[left]; b=df_uint8_metadata_comparison[right]
    valid=a.notna()&b.notna()&b.abs().lt(float('inf')).fillna(False)
    exact=a.eq(b)&valid
    comparison_rows.append(dict(filename_attribute=left,metadata_attribute=right,groups=len(a),comparable=int(valid.sum()),exact_matches=int(exact.sum()),exact_match_pct=100*exact.sum()/valid.sum() if valid.any() else None,median_abs_difference=float((a[valid]-b[valid]).abs().median()) if valid.any() else None))
df_uint8_semantics_summary=pd.DataFrame(comparison_rows)
# Test the joint four-token hypothesis, not just four independent percentages.
raw_key_pairs=[('filename_int_1','center_x'),('filename_int_2','center_y'),('filename_int_3','ais_length_raw_numeric'),('filename_int_4','ais_width_raw_numeric')]
all_comparable=pd.Series(True,index=df_uint8_metadata_comparison.index)
all_match=pd.Series(True,index=df_uint8_metadata_comparison.index)
for left,right in raw_key_pairs:
    a=df_uint8_metadata_comparison[left]; b=df_uint8_metadata_comparison[right]
    comparable=a.notna() & b.notna() & b.abs().lt(float('inf')).fillna(False)
    match=a.eq(b).fillna(False) & comparable
    df_uint8_metadata_comparison[f'flag_{left}_matches_{right}']=match
    all_comparable &= comparable
    all_match &= match
# Keep missing/unassessable separate from genuine disagreements.
df_uint8_metadata_comparison['four_integer_match_status']='unassessable'
df_uint8_metadata_comparison.loc[all_comparable,'four_integer_match_status']='mismatch'
df_uint8_metadata_comparison.loc[all_comparable & all_match,'four_integer_match_status']='exact_match'
df_uint8_joint_match_summary=df_uint8_metadata_comparison.groupby('four_integer_match_status').size().reindex(['exact_match','mismatch','unassessable'],fill_value=0).rename('group_count').reset_index()
display(df_uint8_joint_match_summary)
display(df_ship_quality_summary)
display(df_uint8_semantics_summary)
display(df_scenes.groupby(['dataset','product_type'])[['range_pixel_spacing_m','azimuth_pixel_spacing_m']].agg(['min','median','max']))
display(df_scenes.metadata_polarization_status.value_counts())

# Original notebook cell 16
expected_ids=set(df_observations.observation_id.dropna())
actual_ids=set(df_ships.observation_id.dropna())
checks=[('xml_replays',int(df_xml_replay_audit.flag_replay_valid.sum()),len(df_xml_parse_audit)),('raw_ship_count',len(df_ship_raw),len(df_observations)),('normalized_ship_count',len(df_ships),len(df_observations)),('unique_ship_record_ids',df_ships.xml_record_id.nunique(),len(df_ships)),('nonmissing_observation_ids',int(df_ships.observation_id.notna().sum()),len(df_ships)),('unique_observation_ids',df_ships.observation_id.nunique(),len(df_ships)),('image_keys_without_xml',len(expected_ids-actual_ids),0),('xml_keys_without_image',len(actual_ids-expected_ids),0),('scene_metadata_count',len(df_scene_metadata),len(df_scenes_phase2)),('unique_scene_metadata_keys',df_scene_metadata.scene_id.nunique(),len(df_scene_metadata)),('scene_count_preserved',len(df_scenes),len(df_scenes_phase2)),('scene_metadata_joins',int(df_scenes.metadata_join_status.eq('both').sum()),len(df_scenes)),('metadata_product_id_matches',int(df_scenes.flag_metadata_product_id_match.sum()),len(df_scenes)),('metadata_product_type_matches',int(df_scenes.flag_metadata_product_type_match.sum()),len(df_scenes)),('acquisition_scalar_count_preserved',len(df_acquisition_raw),len(df_acquisition_scalar_inventory)),('standalone_candidate_count_preserved',len(df_uint8_metadata_comparison),len(assoc))]
df_phase4_readiness=pd.DataFrame(checks,columns=['check','observed','expected'])
df_phase4_readiness['flag_matches_target']=df_phase4_readiness.observed.eq(df_phase4_readiness.expected)
review=[('unmapped_ship_fields',len(df_unmapped_ship_fields)),('repaired_callsign_placeholders',int(df_ships.flag_callsign_repaired_placeholder.sum())),('records_with_replacement_character',int(df_ships.flag_record_replacement_character.sum())),('missing_ais_dimensions',int((~df_ships.flag_ais_geometry_available).sum())),('missing_mt_dimensions',int((~df_ships.flag_mt_geometry_available).sum())),('ais_width_gt_length',int(df_ships.flag_ais_width_gt_length.sum())),('mt_width_gt_length',int(df_ships.flag_mt_width_gt_length.sum())),('nonfinite_match_error_rate',int(df_ships.status_match_length_error_rate.eq('nonfinite').sum())),('chip_extent_nonmatch_or_unassessable',int((~df_ships.flag_documented_chip_extent_match.fillna(False)).sum())),('absolute_orbit_disagreement',int((~df_scenes.flag_metadata_absolute_orbit_match).sum())),('data_take_disagreement',int((~df_scenes.flag_metadata_data_take_match).sum())),('metadata_polarization_unavailable',int(df_scenes.metadata_polarization_status.eq('unavailable').sum())),('metadata_polarization_mismatch',int(df_scenes.metadata_polarization_status.eq('mismatch').sum())),('missing_sampling_spacing',int(df_scenes[['range_pixel_spacing_m','azimuth_pixel_spacing_m']].isna().any(axis=1).sum())),('standalone_candidates_without_unique_xml',int(df_uint8_metadata_comparison.metadata_match_status.ne('both').sum()))]
df_phase4_review_metrics=pd.DataFrame(review,columns=['metric','count'])
# Report actual UTC differences; AIS epoch interpretation is provisional.
df_time_offset_summary=df_ships.groupby(['dataset','product_type']).derived_ais_sar_time_offset_sec.agg(['count','min','median','max']).reset_index()
display(df_phase4_readiness); display(df_phase4_review_metrics); display(df_time_offset_summary)
print(f'Structural checks passed: {df_phase4_readiness.flag_matches_target.sum()}/{len(df_phase4_readiness)}')
print('Nonzero semantic review counts are not automatically failures.')

# Original notebook cell 18
PHASE4_TABLES={name:globals()[name] for name in ['df_xml_replay_audit','df_ship_raw','df_ships','df_ship_normalization_rules','df_ais_type_mapping','df_ship_field_quality','df_unmapped_ship_fields','df_acquisition_raw','df_acquisition_xml','df_acquisition_typed','df_scene_metadata','df_acquisition_normalization_rules','df_acquisition_field_quality','df_scenes','df_scene_normalization_audit','df_ship_quality_summary','df_ship_class_summary','df_mt_class_summary','df_uint8_metadata_comparison','df_uint8_semantics_summary','df_uint8_joint_match_summary','df_phase4_readiness','df_phase4_review_metrics','df_time_offset_summary']}
large_tables={'df_ship_raw','df_ships','df_acquisition_raw','df_acquisition_xml','df_acquisition_typed','df_scene_metadata','df_scenes','df_uint8_metadata_comparison'}
export_rows=[]
if _run_config.export_csv:
    for name,frame in PHASE4_TABLES.items():
        folder=PHASE4_OUTPUT_ROOT/('dataframes' if name in large_tables else 'reports'); folder.mkdir(exist_ok=True)
        target=folder/f'{name}.csv'
        copy=frame.copy()
        for col in copy.select_dtypes(include='object').columns:
            copy[col]=copy[col].map(lambda v:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,tuple,dict)) else v)
        copy.to_csv(target,index=False,encoding='utf-8-sig')
        restored_csv=pd.read_csv(target,encoding='utf-8-sig',low_memory=False)
        assert len(restored_csv)==len(frame),name
        export_rows.append(dict(dataframe=name,relative_filepath=target.relative_to(PHASE4_OUTPUT_ROOT).as_posix(),rows=len(frame),columns=len(frame.columns),size_bytes=target.stat().st_size,sha256=sha256_file(target)))
        del restored_csv,copy
checkpoint_path=PHASE4_OUTPUT_ROOT/'opensarship_metadata.json.gz'
checkpoint=dict(phase=4,checkpoint_version='1.0',created_utc=datetime.now(timezone.utc).isoformat(),pandas_version=pd.__version__,configuration=configuration,phase2_checkpoint=str(PHASE2_CHECKPOINT_FILE),phase2_sha256=sha256_file(PHASE2_CHECKPOINT_FILE),phase3_checkpoint=str(PHASE3_CHECKPOINT_FILE),phase3_sha256=sha256_file(PHASE3_CHECKPOINT_FILE),structural_ready=bool(df_phase4_readiness.flag_matches_target.all()),dataframes=PHASE4_TABLES)
write_checkpoint(checkpoint,checkpoint_path,compression='gzip')
restored=read_checkpoint(checkpoint_path,compression='gzip')
for name,frame in PHASE4_TABLES.items(): pd.testing.assert_frame_equal(frame,restored['dataframes'][name],check_dtype=True,check_exact=True)
del restored
manifest=dict(phase=4,created_utc=checkpoint['created_utc'],pandas_version=pd.__version__,phase2_checkpoint=checkpoint['phase2_checkpoint'],phase2_sha256=checkpoint['phase2_sha256'],phase3_checkpoint=checkpoint['phase3_checkpoint'],phase3_sha256=checkpoint['phase3_sha256'],checkpoint=checkpoint_path.name,checkpoint_sha256=sha256_file(checkpoint_path),checkpoint_size_bytes=checkpoint_path.stat().st_size,structural_ready=checkpoint['structural_ready'],semantic_review_required=True,final_image_association_complete=False,redundancy_analysis_complete=False,exports=export_rows,readiness=df_phase4_readiness.to_dict('records'))
with (PHASE4_OUTPUT_ROOT/'export_manifest.json').open('w',encoding='utf-8') as stream: json.dump(manifest,stream,indent=2,ensure_ascii=False)
print(f'Validated CSV exports: {len(export_rows)}')
print(f'Exact checkpoint matches: {len(PHASE4_TABLES)}')
print(f'Compressed checkpoint: {checkpoint_path.stat().st_size/1024**2:.2f} MiB')
print(f'Output: {PHASE4_OUTPUT_ROOT}')
print('Ready for review' if checkpoint['structural_ready'] else 'Structural validation failed; review reports before proceeding')
