from opensarship.xml import parse_xml_bytes

def test_audited_repair_and_numeric_refusal():
    raw=b'<ShipList>\n<ship>\n<Name>A & B</Name>\n</ship>\n<\\ShipList>'
    root,audit=parse_xml_bytes(raw)
    assert root.find('ship/Name').text=='A & B'
    assert audit['parse_status']=='repaired' and audit['repair_event_count']==2
    assert audit['flag_repair_ship_counts_match']
    root,audit=parse_xml_bytes(b'<ShipList>\n<ship>\n<Length>1\x012</Length>\n</ship>\n</ShipList>')
    assert root is None and audit['parse_status']=='failed'

def test_legacy_callsign_exact_reversible_and_idempotent():
    import json
    import xml.etree.ElementTree as ET
    raw = (b'<?xml version="1.0" encoding="UTF-8"?>\r\n<ShipList>\r\n<ship>\r\n'
           b'<AISShipInformation>\r\n<Name>A & B <</Name>\r\n'
           b'<Callsign>\xa3\xad \xa3\xad</Callsign>\r\n'
           b'</AISShipInformation>\r\n</ship>\r\n<\\ShipList>\r\n')
    root,audit=parse_xml_bytes(raw,include_repaired_bytes=True)
    assert audit['lossy_replacement_count']==0 and audit['flag_repair_ship_counts_match']
    assert root.find('ship/AISShipInformation/Callsign').text=='－ －'
    assert root.find('ship/AISShipInformation/Name').text=='A & B <'
    expected=raw.replace(b'\xa3\xad \xa3\xad','－ －'.encode()).replace(b'A & B <',b'A &amp; B &lt;').replace(b'<\\ShipList>',b'</ShipList>')
    assert audit['repaired_bytes']==expected
    assert ET.fromstring(expected).find('ship/AISShipInformation/Callsign').text.encode('gb2312')==b'\xa3\xad \xa3\xad'
    event=next(e for e in json.loads(audit['repair_events_json']) if e['field']=='Callsign')
    assert event['repair_counts']=={'legacy_gb2312_callsign_transcoded':1}
    assert event['before_hex'] and event['after_hex']
    assert parse_xml_bytes(expected)[1]['parse_status']=='success'


def test_legacy_callsign_rule_is_not_general_guess():
    for field, raw in [('Name',b'\xa3\xad \xa3\xad'),('Callsign',b'X\xa3\xad'),('Callsign',b'\xa3\xad')]:
        root,audit=parse_xml_bytes(b'<ShipList>\n<ship>\n<'+field.encode()+b'>'+raw+b'</'+field.encode()+b'>\n</ship>\n</ShipList>')
        assert root is not None and audit['lossy_replacement_count']>0
        assert 'legacy_gb2312_callsign_transcoded' not in audit['repair_type']
