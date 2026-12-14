"""Build supplementary metadata; never invoke source preparation."""
from pathlib import Path
from .source_taxonomies import generate_vessel_taxonomy
from .observation_reconstruction import generate_observation_reconstruction
from .orientation_enhancements import build_orientation
from .omitted_observations import build_omissions


def build_enhancements(root, *, offline=True, ground_plane=False, directional_recovery=False, enhancement_version='unsplit_v1'):
    """Generate independent classifications, then observation reconstruction.

    Each public generator checks the finalized source and verified ETL. Future
    enhancement stages belong here; external retrieval is not implemented.
    """
    root=Path(root).resolve()
    print('Enhancement 1 of 4: Independent vessel taxonomies')
    taxonomy=generate_vessel_taxonomy(root,offline=offline)
    print('Enhancement 2 of 4: Observation-centric metadata reconstruction')
    reconstruction=generate_observation_reconstruction(root,offline=offline)
    print('Enhancement 3 of 4: Directional orientation candidates and quarantine')
    orientation=build_orientation(root)
    print('Enhancement 4 of 4: Omitted observations and images')
    omissions=build_omissions(root)
    result={'vessel_taxonomy':taxonomy,'observation_reconstruction':reconstruction,'vessel_orientation':orientation,'omitted_observations':omissions}
    if ground_plane:
        from .ground_plane_quality import run
        print('Optional imagery enhancement: verified ground-plane and mask-aware candidate chips',flush=True)
        result.update(run(root,enhancement_version))
    if directional_recovery:
        from .directional_recovery import run as recover
        print('Optional directional recovery and matched-product validation',flush=True)
        result['directional_recovery']=recover(root,enhancement_version)
    return result
