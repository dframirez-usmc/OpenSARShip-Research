"""Build supplementary metadata; never invoke source preparation."""
from pathlib import Path
from .source_taxonomies import generate_vessel_taxonomy
from .observation_reconstruction import generate_observation_reconstruction
from .orientation_enhancements import build_orientation


def build_enhancements(root, *, offline=True):
    """Generate independent classifications, then observation reconstruction.

    Each public generator checks the finalized source and verified ETL. Future
    enhancement stages belong here; external retrieval is not implemented.
    """
    root=Path(root).resolve()
    print('Enhancement 1 of 3: Independent vessel taxonomies')
    taxonomy=generate_vessel_taxonomy(root,offline=offline)
    print('Enhancement 2 of 3: Observation-centric metadata reconstruction')
    reconstruction=generate_observation_reconstruction(root,offline=offline)
    print('Enhancement 3 of 3: Directional orientation candidates and quarantine')
    orientation=build_orientation(root)
    return {'vessel_taxonomy':taxonomy,'observation_reconstruction':reconstruction,'vessel_orientation':orientation}
