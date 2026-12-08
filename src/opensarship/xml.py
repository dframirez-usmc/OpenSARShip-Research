"""Strict and auditable XML repair, shared by Phases 3 and 4."""
from collections import Counter
import hashlib, json, re
import xml.etree.ElementTree as ET
from .width_migration import LEGACY_TAG

def local_tag(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def direct_children(node, name):
    return [child for child in node if local_tag(child.tag) == name]


# Schema-derived allowlist: only known scalar ship fields, not structural tags.
SHIP_SCALAR_FIELDS = {'Width', 'Length_error_rate', 'Center_latitude', 'Name', 'Center_y', 'Nav_Status', 'Distance_error', 'LowerRight_y', 'Tail_y', 'Incidence', 'Elaborated_type', 'MMSI', 'Center_longitude', 'Interference', 'Gross_tonnage', 'Slant_Range_Time', 'Width_extreme', 'Port', 'Pos_Acc', 'Latitude', 'SlantRangeTime', 'Sog', 'Length', 'Head_x', 'Draught', 'Center_x', 'Cog', 'Head_y', 'Longitude', 'Time_UTC', 'North_Direction', 'Year_built', 'Time', 'Length_overall', 'Deadweight', 'UpperLeft_x', 'Manual_Length', 'Msgid', 'Elevation', 'Projected_Longitude', 'Multi_ship', 'LowerRight_x', 'Callsign', 'True_Head', 'Chip_Direction', 'Flag', 'IMO', 'Length_error', 'Projected_Latitude', 'Tail_x', 'UpperLeft_y', 'Rot', 'Ship_Type'}
SHIP_SCALAR_FIELDS.add(LEGACY_TAG)  # Repair verified upstream archives before schema migration.
TEXT_FIELDS = {"Name", "Callsign", "Flag", "Elaborated_type", "Time", "Time_UTC"}
STRUCTURAL_FIELDS = {"ShipList", "ship", "SARShipInformation", "AISShipInformation",
                     "MatchInformation", "MarineTrafficInformation", "ChipNoise"}
LEAF_LINE = re.compile(r"^([ \t]*<([A-Za-z_][A-Za-z0-9_.-]*)>)(.*)(</\2>[ \t]*)$")
ENTITY_PATTERN = re.compile(r"&(?:amp;|lt;|gt;|apos;|quot;|#[0-9]+;|#x[0-9A-Fa-f]+;)")
MAX_REPAIR_PASSES = 2000
LEGACY_CALLSIGN_PLACEHOLDER = b"\xa3\xad \xa3\xad"
# Observed in 14 fields across five UTF-8-declared source documents.
# GB2312/GBK interpretation is reversible, not proof of the historical codec.


def xml_char_allowed(codepoint):
    return (codepoint in (9, 10, 13) or 0x20 <= codepoint <= 0xD7FF
            or 0xE000 <= codepoint <= 0xFFFD or 0x10000 <= codepoint <= 0x10FFFF)


def error_context(raw, error):
    """Expose actual offending bytes (bounded) for the next debugging iteration."""
    if not isinstance(error, ET.ParseError) or not hasattr(error, "position"):
        return None
    line, column = error.position
    lines = re.split(rb"\r\n|\n|\r", raw)
    if not 1 <= line <= len(lines):
        return json.dumps({"line": line, "column": column})
    line_bytes = lines[line - 1]
    # Expat's column may be a character rather than a byte offset. Keep the full
    # ordinary XML line; for an exceptionally long line use a bounded window.
    start = max(0, column - 160) if len(line_bytes) > 512 else 0
    end = min(len(line_bytes), start + 512)
    excerpt = line_bytes[start:end]
    return json.dumps({"line": line, "column": column, "excerpt_byte_start": start,
                       "line_byte_length": len(line_bytes), "excerpt_repr": repr(excerpt),
                       "excerpt_hex": excerpt.hex(),
                       "previous_line_repr": repr(lines[line-2][:200]) if line > 1 else None,
                       "next_line_repr": repr(lines[line][:200]) if line < len(lines) else None},
                      ensure_ascii=True)


def ship_tag_counts(raw):
    return (len(re.findall(rb"<ship(?:\s+[^<>]*)?>", raw)),
            len(re.findall(rb"</ship\s*>", raw)))


def repair_leaf_line(line_bytes):
    """Repair only a known scalar leaf on the parser-reported line.

    XML escaping is lossless for literal text. The exact observed GB2312
    callsign placeholder is reversibly transcoded before any lossy fallback.
    Other invalid Unicode bytes or XML 1.0
    characters are replaced by U+FFFD ONLY in textual fields, with original
    bytes preserved in the audit. Do not repair malformed numeric values by
    guessing their content. Return None for unsupported structures.
    """
    line = line_bytes.decode("utf-8", errors="surrogateescape")
    match = LEAF_LINE.fullmatch(line)
    if not match or match.group(2) not in SHIP_SCALAR_FIELDS:
        return None
    prefix, field, value, suffix = match.groups()
    # Do not flatten known XML markup or CDATA/comment/PI constructs.
    embedded_tags = re.findall(r"</?([A-Za-z_][A-Za-z0-9_.-]*)\b", value)
    if any(t in SHIP_SCALAR_FIELDS | STRUCTURAL_FIELDS for t in embedded_tags):
        return None
    if any(token in value for token in ("<![CDATA[", "<!--", "<?", "<!DOCTYPE")):
        return None
    repairs = Counter()
    # Only this exact observed value is eligible. Never guess a codec for
    # unknown byte sequences, other fields, or already valid Unicode text.
    if field == "Callsign" and value.encode("utf-8", errors="surrogateescape") == LEGACY_CALLSIGN_PLACEHOLDER:
        decoded = LEGACY_CALLSIGN_PLACEHOLDER.decode("gb2312", errors="strict")
        if decoded.encode("gb2312", errors="strict") != LEGACY_CALLSIGN_PLACEHOLDER:
            raise UnicodeError("Legacy callsign repair is not reversible")
        value = decoded
        repairs["legacy_gb2312_callsign_transcoded"] += 1
    pieces = []
    i = 0
    while i < len(value):
        ch = value[i]
        cp = ord(ch)
        if not xml_char_allowed(cp):
            if field not in TEXT_FIELDS:
                return None
            pieces.append("\ufffd")
            repairs["invalid_utf8_byte_replacement" if 0xDC80 <= cp <= 0xDCFF
                    else "illegal_xml_character_replacement"] += 1
            i += 1
            continue
        if ch == "&":
            entity = ENTITY_PATTERN.match(value, i)
            if entity:
                token = entity.group()
                if token.startswith("&#"):
                    try:
                        num = int(token[3:-1], 16) if token.startswith("&#x") else int(token[2:-1])
                        valid = xml_char_allowed(num)
                    except ValueError:
                        valid = False
                    if not valid:
                        # An invalid numeric entity is not a valid character;
                        # preserve its original literal spelling, not a guess.
                        pieces.append("&amp;" + token[1:])
                        repairs["invalid_numeric_entity_literalized"] += 1
                    else:
                        pieces.append(token)
                else:
                    pieces.append(token)
                i = entity.end()
                continue
            pieces.append("&amp;")
            repairs["bare_or_unknown_ampersand_escaped"] += 1
        elif ch == "<":
            pieces.append("&lt;")
            repairs["literal_less_than_escaped"] += 1
        elif ch == ">" and value[max(0,i-2):i] == "]]":
            pieces.append("&gt;")
            repairs["cdata_terminator_escaped"] += 1
        else:
            pieces.append(ch)
        i += 1
    if not repairs:
        return None
    repaired = (prefix + "".join(pieces) + suffix).encode("utf-8")
    lossy = repairs["invalid_utf8_byte_replacement"] + repairs["illegal_xml_character_replacement"]
    return repaired, field, dict(repairs), lossy


def parse_xml_bytes(raw, *, include_repaired_bytes=False):
    """Strict parse, then bounded, auditable repairs on known ShipList syntax.

    No recovery-mode parser, no deleted ship records, no edits to source files.
    Repairs can be chained; a repaired document must pass strict parsing and
    preserve the original ship opening/closing-tag counts.
    """
    result = dict(parse_status="failed", xml_repaired=False, repair_type=None,
                  original_error=None, final_error=None, parsed_sha256=None,
                  original_error_context=None, final_error_context=None,
                  repair_event_count=0, lossy_replacement_count=0,
                  repair_events_json="[]", flag_repair_requires_field_review=False,
                  raw_ship_open_count=None, raw_ship_close_count=None,
                  flag_repair_ship_counts_match=None)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        result["original_error"] = str(exc)
        result["original_error_context"] = error_context(raw, exc)
        last_error = exc
    else:
        result.update(parse_status="success", parsed_sha256=hashlib.sha256(raw).hexdigest())
        return root, result

    # Only the observed ShipList schema is eligible for automatic repair.
    if not re.match(rb"(?:\xef\xbb\xbf)?\s*(?:<\?xml[^?]*\?>\s*)?<ShipList\s*>", raw):
        result.update(final_error=str(last_error), final_error_context=error_context(raw,last_error))
        return None, result
    declared = re.search(rb"encoding\s*=\s*['\"]([^'\"]+)['\"]", raw[:256], re.I)
    if declared and declared.group(1).lower() not in (b"utf-8", b"utf8"):
        result.update(final_error="Unsupported encoding for automatic repair: " + repr(declared.group(1)),
                      final_error_context=error_context(raw,last_error))
        return None, result

    open_count, close_count = ship_tag_counts(raw)
    result.update(raw_ship_open_count=open_count, raw_ship_close_count=close_count)
    candidate = raw
    events = []
    # A file can have BOTH a malformed terminal tag and earlier text errors.
    terminal = re.search(rb"<\\ShipList>(\s*)$", candidate)
    if terminal:
        offset = terminal.start()
        before = terminal.group(0)
        after = b"</ShipList>" + terminal.group(1)
        events.append(dict(line=len(re.findall(rb"\r\n|\r|\n", candidate[:offset]))+1,
            column=None, field="ShipList", repair_counts={"terminal_backslash_ShipList":1},
            before_hex=before.hex(), after_hex=after.hex(), before_repr=repr(before),
            after_repr=repr(after), lossy_replacement_count=0, parser_error=str(last_error)))
        candidate = candidate[:offset] + after

    root = None
    for _ in range(MAX_REPAIR_PASSES + 1):
        try:
            root = ET.fromstring(candidate)
            last_error = None
            break
        except ET.ParseError as exc:
            last_error = exc
            line, column = exc.position
            # Split only on actual XML line separators, not illegal control bytes.
            parts = re.split(rb"(\r\n|\n|\r)", candidate)
            idx = 2 * (line - 1)
            if idx < 0 or idx >= len(parts) or len(events) >= MAX_REPAIR_PASSES:
                break
            before = parts[idx]
            repaired = repair_leaf_line(before)
            if repaired is None:
                break
            after, field, counts, lossy = repaired
            if after == before:
                break
            events.append(dict(line=line, column=column, field=field, repair_counts=counts,
                before_hex=before.hex(), after_hex=after.hex(), before_repr=repr(before),
                after_repr=repr(after), lossy_replacement_count=lossy, parser_error=str(exc)))
            parts[idx] = after
            candidate = b"".join(parts)

    result.update(repair_event_count=len(events),
                  repair_events_json=json.dumps(events, ensure_ascii=True),
                  lossy_replacement_count=sum(e["lossy_replacement_count"] for e in events),
                  flag_repair_requires_field_review=any(e["field"] != "ShipList" for e in events),
                  repair_type=";".join(sorted({k for e in events for k in e["repair_counts"]})) or None)
    if root is None:
        result.update(final_error=str(last_error), final_error_context=error_context(candidate,last_error))
        return None, result
    count_ok = (local_tag(root.tag) == "ShipList" and open_count == close_count
                and len(direct_children(root, "ship")) == open_count
                and ship_tag_counts(candidate) == (open_count,close_count))
    result["flag_repair_ship_counts_match"] = count_ok
    if not count_ok:
        result["final_error"] = "Repair rejected: ShipList root or ship record counts changed"
        return None, result
    result.update(parse_status="repaired", xml_repaired=True,
                  parsed_sha256=hashlib.sha256(candidate).hexdigest())
    if include_repaired_bytes:
        result["repaired_bytes"] = candidate
    return root, result

