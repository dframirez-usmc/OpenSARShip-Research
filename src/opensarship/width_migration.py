"""Reversible, byte-preserving migration from the approved v0.11 source schema.

The old spelling is deliberately isolated here for verification of original
archives and historical references. No original value or identifier is changed.
"""
from __future__ import annotations
from dataclasses import replace
import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET
import pandas as pd

LEGACY_TAG = 'Breadth_extreme'
WIDTH_TAG = 'Width_extreme'
LEGACY_FIELD = 'mt_breadth_extreme_m'
WIDTH_FIELD = 'mt_width_extreme_m'
SCHEMA = 'opensarship-width-migration-v1'


class UnverifiedXML(ValueError):
    """Neither the historical nor the exact migrated bytes match the anchor."""


def identity(raw):
    return len(raw), hashlib.sha256(raw).hexdigest()


def _tags(raw, old, new):
    return raw.replace(f'<{old}>'.encode(), f'<{new}>'.encode()).replace(f'</{old}>'.encode(), f'</{new}>'.encode())


def migrate_xml_bytes(raw, expected):
    """Accept only pinned repaired bytes or their exact reversible transformation.

    Strict XML parsing and tree equivalence reject changes outside the direct
    MarineTraffic scalar field (including comments, attributes and text).
    """
    if identity(raw) == expected:
        original = raw
    else:
        original = _tags(raw, WIDTH_TAG, LEGACY_TAG)
        if identity(original) != expected:
            raise UnverifiedXML('XML does not match approved historical bytes')
    parser = lambda: ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    before = ET.fromstring(original, parser=parser())
    n = 0
    for parent in before.iter():
        for child in parent:
            if child.tag == WIDTH_TAG:
                raise ValueError('Unexpected pre-existing width tag in historical XML')
            if child.tag == LEGACY_TAG:
                if parent.tag != 'MarineTrafficInformation' or len(child) or child.attrib:
                    raise ValueError('Unexpected historical width-field structure')
                if sum(c.tag == LEGACY_TAG for c in parent) != 1:
                    raise ValueError('Duplicate historical width field')
                child.tag = WIDTH_TAG
                n += 1
    transformed = _tags(original, LEGACY_TAG, WIDTH_TAG)
    # Exactly one opening and one closing tag per scalar field. Reject hidden
    # occurrences inside comments, attributes, processing instructions or text.
    if original.count(f'<{LEGACY_TAG}>'.encode()) != n or original.count(f'</{LEGACY_TAG}>'.encode()) != n:
        raise ValueError('Unexpected historical XML tag spelling or context')
    after = ET.fromstring(transformed, parser=parser())
    if ET.tostring(before) != ET.tostring(after) or _tags(transformed, WIDTH_TAG, LEGACY_TAG) != original:
        raise ValueError('Width migration is not exactly reversible and value preserving')
    if raw not in (original, transformed):
        raise UnverifiedXML('Partially or incorrectly migrated XML document')
    return transformed, n


def derive_width_manifest(dataset, manifest):
    """Compute current identities from independently anchored XML bytes only."""
    from .preparation import ROOT_NAMES
    from .reference_capture import FILE_COLUMNS, digest_rows
    from .acquisition import check_plain
    after = dict(manifest.after)
    changes, pending = [], []
    rows = []
    for r in manifest.rows:
        dest = r['destination']
        if not dest:
            continue
        size, digest = after[dest]
        if r['file_kind'] == 'xml':
            p = Path(dataset)/dest
            check_plain(p)
            raw = p.read_bytes()
            normalized, count = migrate_xml_bytes(raw, (size, digest))
            new_size, new_digest = identity(normalized)
            if count:
                changes.append({'path':dest,'old_size_bytes':size,'old_sha256':digest,
                                'new_size_bytes':new_size,'new_sha256':new_digest,'fields_renamed':count})
            if normalized != raw:
                pending.append(dest)
            size, digest = after[dest] = (new_size, new_digest)
        rows.append(dict(dataset=ROOT_NAMES[dest.split('/')[0]], original_relative_path=dest.split('/',1)[1],
                         size_bytes=str(size), sha256=digest, file_kind=r['file_kind']))
    meta = {**manifest.metadata, 'expected_file_inventory':digest_rows(pd.DataFrame(rows),FILE_COLUMNS,['dataset','original_relative_path']),
            'width_migration':{'schema':SCHEMA,'xml_files_changed':len(changes),'fields_renamed':sum(r['fields_renamed'] for r in changes),'xml_files':sorted(changes,key=lambda r:r['path'])}}
    return replace(manifest, after=after, metadata=meta), pending


def apply_width_migration(dataset, legacy, current, pending):
    """Modify private staging only; never rewrite the original archives."""
    import os, tempfile
    for rel in pending:
        p = Path(dataset)/rel
        raw = p.read_bytes()
        normalized, _ = migrate_xml_bytes(raw, legacy.after[rel])
        if identity(normalized) != current.after[rel]:
            raise ValueError(f'Width migration identity changed: {rel}')
        fd, name = tempfile.mkstemp(prefix='.width-',dir=p.parent)
        try:
            with os.fdopen(fd,'wb') as f:
                f.write(normalized)
            os.replace(name,p)
        finally:
            Path(name).unlink(missing_ok=True)
