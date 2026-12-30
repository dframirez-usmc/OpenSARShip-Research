"""Independent, typed, manifest-bound local Sentinel-1 evidence components."""
import csv
from pathlib import Path
import tempfile

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..split_exports import digest, require, verify_manifest, write_json


def publish(root, family_parts, schema, parents, specs, relations, summary, *, extras=None,csv_tables=()):
    import pyarrow as pa
    import pyarrow.parquet as pq
    require(set(specs)==set(relations),"Evidence relation coverage differs")
    extras=extras or {}
    identity=dict(schema=schema,parents=parents,relations={k:digest(v) for k,v in relations.items()},
                  summary_sha256=digest(summary),extras={k:digest(v) for k,v in extras.items()})
    family=directory(root,*family_parts,create=True)
    dest=family/digest(identity)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=family,prefix=".stage-") as tmp:
            stage=Path(tmp)/dest.name
            stage.mkdir()
            types=dict(s=pa.string(),i=pa.int64(),f=pa.float64(),b=pa.bool_())
            for name,spec in specs.items():
                fields=[s.split(":") for s in spec.split()]
                table=pa.Table.from_pylist(relations[name],schema=pa.schema([(k,types[t]) for k,t in fields]))
                pq.write_table(table,stage/(name+".parquet"),compression="zstd")
                if name in csv_tables:
                    with (stage/(name+".csv")).open("w",encoding="utf-8",newline="") as f:
                        writer=csv.DictWriter(f,fieldnames=table.column_names)
                        writer.writeheader()
                        writer.writerows(table.to_pylist())
            for name,data in extras.items():
                write_json(stage/name,data)
            write_json(stage/"summary.json",summary)
            files={p.name:acq.hash_file(p) for p in stage.iterdir()}
            write_json(stage/"manifest.json",dict(schema=schema,identity=identity,identity_sha256=stage.name,
                counts={k:len(v) for k,v in relations.items()},files=files))
            verify_manifest(stage,schema)
            acq.publish_directory(stage,dest)
    bulk_verify(dest,schema)
    return dest,summary


def bulk_verify(path,schema):
    acq.check_plain(path)
    require(path.is_dir(),"Expected evidence directory")
    for p in path.iterdir():
        acq.check_plain(p)
    return verify_manifest(path,schema)
