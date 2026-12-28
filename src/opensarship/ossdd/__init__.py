"""OSSDD source acquisition and verified standalone ingestion."""
from pathlib import Path

from .. import acquisition as acq
from . import acquisition, catalog, inventory


def setup(root, *, offline=False, assume_yes=False, anonymous=False, prompt_token=False, token=None):
    """Explicitly build/reuse OSSDD without altering canonical or benchmark data."""
    root = Path(root)
    archive, source = acquisition.acquire(root, offline=offline, assume_yes=assume_yes,
                                           anonymous=anonymous, prompt_token=prompt_token, token=token)
    source_dir, manifest = inventory.extract(root, archive, source)
    catalog_dir, summary = catalog.build(root, source_dir, source, manifest)
    return dict(metrics=summary, digests=dict(archive=source["archive_sha256"],
                extracted_inventory=manifest["inventory_sha256"],
                catalog=acquisition.sha256(catalog_dir / "manifest.json")),
                local=dict(source=acq.ordinary_path(source_dir), catalog=acq.ordinary_path(catalog_dir)))
