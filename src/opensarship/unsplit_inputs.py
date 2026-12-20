"""Compatibility export for callers that still require enhancements/vqa_inputs."""
from pathlib import Path
import shutil
import tempfile

from . import acquisition as acq, measurement_inputs as measurements
from .pipeline import sha256_file
from .preparation import latest_prepared
from .split_exports import SCHEMA, VERSION, digest, require, verify_manifest, write_json

# Read-only keys of the retired producer with LF and CRLF checkouts respectively.
_LEGACY = ("384c81daae44f39c291141c74c7ec4c30eb4546cd28cea4dc964554d143c3920",
           "6039e2fb64427a47982cd39d243202eeee76ded6c2707cb5d7d17eb617b54dae")


def build_unsplit_inputs(root, enhancement_version="v1"):
    """Keep prior sample namespaces when the verified measurements still agree."""
    root = Path(root).resolve()
    cfg, _, _ = latest_prepared(root)
    native = measurements.build(root, cfg, enhancement_version)
    manifest = verify_manifest(native, SCHEMA)
    source = manifest["identity"]
    common = {k:source[k] for k in ("schema", "input_mode", "enhancement_version", "phase_checkpoints",
              "reference_sha256", "orientation_manifest_sha256", "omissions_manifest_sha256",
              "taxonomy_manifest_sha256", "reconstruction_manifest_sha256")}
    common.update(version=VERSION, pyarrow_version=source["pyarrow"],
                  assembler_sha256=source["generators"]["split_exports.py"],
                  catalog_sha256=source["generators"]["research_catalog.py"])
    parent = root/"enhancements/vqa_inputs"/enhancement_version
    identity = dict(common, generator_sha256=sha256_file(Path(__file__)),
                    measurement_manifest=sha256_file(native/"manifest.json"))
    dest = parent/digest(identity)
    prior = [parent/digest(dict(common, generator_sha256=h)) for h in _LEGACY]
    existing = [p for p in [*prior, dest] if p.exists()]
    require(len(existing) <= 1, "Ambiguous unsplit input namespace")
    if existing:
        dest = existing[0]
        acq.check_plain(dest)
        old = verify_manifest(dest, SCHEMA)
        require(all(old[k] == manifest[k] for k in ("counts", "columns", "json_columns")),
                "Unsplit decoding differs")
        if old["files"]["all.parquet"] != manifest["files"]["all.parquet"]:
            from .vtor_comparison import compare
            compare(dest/"all.parquet", native/"all.parquet", "unsplit")
    else:
        total = len(measurements.load_omissions(root, cfg)[1])
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=parent) as tmp:
            stage = Path(tmp)/dest.name
            stage.mkdir()
            shutil.copyfile(native/"all.parquet", stage/"all.parquet")
            write_json(stage/"manifest.json", dict(manifest, identity=identity, identity_sha256=dest.name,
                       audit_assignment_observations=total,
                       export_omitted_observations=total-manifest["counts"]["all"]["observations"]))
            verify_manifest(stage, SCHEMA)
            acq.publish_directory(stage, dest)
    print("Verified unsplit input", acq.ordinary_path(dest), sep="\n", flush=True)
    return dest
