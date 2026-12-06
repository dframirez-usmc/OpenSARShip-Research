from opensarship.xml import parse_xml_bytes

def test_audited_repair_and_numeric_refusal():
    raw=b'<ShipList>\n<ship>\n<Name>A & B</Name>\n</ship>\n<\\ShipList>'
    root,audit=parse_xml_bytes(raw)
    assert root.find('ship/Name').text=='A & B'
    assert audit['parse_status']=='repaired' and audit['repair_event_count']==2
    assert audit['flag_repair_ship_counts_match']
    root,audit=parse_xml_bytes(b'<ShipList>\n<ship>\n<Length>1\x012</Length>\n</ship>\n</ShipList>')
    assert root is None and audit['parse_status']=='failed'
