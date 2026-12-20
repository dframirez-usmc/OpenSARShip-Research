"""Immutable projections with the same source checks on creation and reuse."""
from pathlib import Path
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import acquisition as acq
from .pipeline import sha256_file
from .runtime import progress
from .split_exports import digest, require, verify_manifest, write_json


def frame(data):
    return pa.Table.from_pandas(data, preserve_index=False).replace_schema_metadata(None)


def publish_tables(root, layer, identity, specs, tables, check=None):
    identity = dict(identity, writer=sha256_file(Path(__file__)), pandas=pd.__version__, pyarrow=pa.__version__)
    parent = acq.filesystem_path(root/"enhancements/vtor"/layer)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent/digest(identity)
    cached = verify_manifest(dest, identity["schema"]) if dest.exists() else None
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = dest if cached else Path(tmp)/dest.name
        if not cached:
            stage.mkdir()
        counts = {}
        for name, expected in progress(tables, total=len(specs),
                                       desc=f"Verify VTOR {layer} tables"):
            require(name in specs and name not in counts, f"Unexpected {layer} relation {name}")
            file = stage/(name+".parquet")
            if not cached:
                pq.write_table(expected, file, compression="zstd")
            require(pq.read_table(file).equals(expected), f"{layer} source mismatch in "+name)
            counts[name] = len(expected)
        require(set(counts) == set(specs), f"{layer} relation coverage differs")
        if check:
            check(stage)
        if cached:
            require(cached["counts"] == counts and set(cached["files"]) == {n+".parquet" for n in counts},
                    f"{layer} manifest coverage differs")
        else:
            write_json(stage/"manifest.json", dict(schema=identity["schema"], identity=identity, identity_sha256=dest.name,
                       counts=counts, files={p.name:sha256_file(p) for p in sorted(stage.iterdir())}))
            verify_manifest(stage, identity["schema"])
            acq.publish_directory(stage, dest)
    action = "Reused and verified" if cached else "Built and verified"
    print(f"{action} {len(counts)} {layer} relations against source records", flush=True)
    return dest
