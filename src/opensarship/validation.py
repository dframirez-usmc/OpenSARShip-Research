"""Reference-snapshot audit, distinct from mandatory structural invariants."""
import pandas as pd
from .runtime import log, status

# Reference values from the supplied, previously executed source notebooks.
REFERENCE={
 'inventory':{'OpenSARShip-1_Patch':5673,'OpenSARShip-1_Patch_Cal':5673,'OpenSARShip-1_Patch_RGB':11346,'OpenSARShip-1_Patch_Uint8':11346,'OpenSARShip-2_Patch':10024,'OpenSARShip-2_Patch_Cal':10024,'OpenSARShip-2_Patch_RGB':19360,'OpenSARShip-2_Patch_Uint8':19360,'filename_classes':20,'source_filename_parses':92806,'standalone_filename_parses':26679,'source_filename_anomalies':0,'coordinate_collisions':0,'normalized_class_agreement':13632,'raw_class_agreement':13580,'polarization_configuration_agreement':13632,'inferred_polarizations':585,'multiple_product_groups':29,'grd_slc_groups':29,'cross_dataset_groups':18,'grd_slc_pairs':30,'cross_dataset_pairs':19,'files_OpenSARShip-1':34161,'files_OpenSARShip-2':58860,'files_OpenSARShip-uint8':26679,'total_files':119700,'products':87,'source_images':92806,'observations':15697,'standalone_jpegs':26679,'standalone_groups':13632,'complete_observations':15697,'expected_slots':92806,'observed_slots':92806,'source_tiffs_without_jpeg':4027,'data_take_groups':57,'candidate_product_pairs':31,'strong_grd_slc_candidates':29,'filename_class_variation':158,'cross_dataset_observations':8038},
 'xml_audit':{'xml_files':174,'readme_files':41,'distinct_readme_hashes':1,'strict_xml_parses':143,'repaired_xml_parses':31,'unresolved_xml_parses':0,'ship_annotations':15697},
 'characterization':{'single_pixel_files':6,'single_pixel_observations':1,'non_square_files':30785,'xml_shape_disagreements':30786,'jpeg_native_shape_disagreements':3,'patch_rgb_png_files':30706,'jpeg_review_cases':4267},
}

REFERENCE.update({'association': {'standalone_groups_metadata_supported': 13632, 'standalone_jpegs_metadata_supported': 26679, 'standalone_jpegs_unresolved': 0, 'observations_filename_ais_class_mismatch': 0, 'observations_filename_ais_class_unassessable': 1736, 'observations_outside_nominal_source_bounds': 0, 'observations_missing_ais_geometry': 1449, 'observations_missing_mt_geometry': 1273}, 'redundancy': {'jpeg_metadata_links': 26679, 'jpeg_high_native_similarity': 22412, 'jpeg_low_information': 2, 'jpeg_other_review': 4265, 'identity_conflict_groups': 17, 'observations_without_accepted_identity': 332, 'canonical_candidate_groups': 12731, 'canonical_component_conflict_observations': 0}, 'population': {'observations': 15697, 'physical_files': 119485, 'original_mt_labels': 101, 'proposed_families': 11, 'proposed_subtypes': 72, 'unmapped_review_observations': 0, 'non_vessel_or_fixed_structure_observations': 11, 'ambiguous_or_unspecified_observations': 214, 'missing_mt_label_observations': 1413, 'single_pixel_patch_observations': 1}})

# The original counts describe the pre-harmonization distribution. These named
# profiles are selected independently of observed metric values. Never silently
# choose the closest matching profile, which would mask population regressions.
REFERENCE_PROFILES = ('original', 'repaired', 'standardized', 'standardized_consolidated')
DEFAULT_REFERENCE_PROFILE = 'standardized_consolidated'


def expected_reference(profile, stage):
    if profile not in REFERENCE_PROFILES:
        raise ValueError(f'Unknown reference profile: {profile}')
    expected = dict(REFERENCE[stage])
    if profile != 'original' and stage == 'xml_audit':
        expected.update(strict_xml_parses=174, repaired_xml_parses=0)
    if profile in ('standardized', 'standardized_consolidated') and stage == 'inventory':
        expected['inferred_polarizations'] = 0
    if profile == 'standardized_consolidated':
        if stage == 'inventory':
            expected.update({'files_OpenSARShip-1': 34121, 'total_files': 119660})
        if stage == 'xml_audit':
            expected['readme_files'] = 1
    return expected


def reference_audit(config, stage, observed, *, report_metrics=False):
    profile = config.reference_profile
    expected=expected_reference(profile, stage)
    rows=[]
    if config.reference_policy=='off':
        status('Reference snapshot comparison','SKIPPED')
    else:
        log(f'Reference profile: {profile}')
        for metric,target in expected.items():
            value=int(observed[metric]); matches=value==target
            rows.append(dict(metric=metric,observed=value,expected=target,delta=value-target,flag_matches_reference=matches))
            if report_metrics:
                log(f'{metric.replace(chr(95), chr(32)).capitalize()}: {value:,} (reference {target:,}; {"matches known snapshot" if matches else "deviation — review"})')
            elif not matches: log(f'Reference deviation — {metric}: {value:,} (reference {target:,})')
        ok=all(r['flag_matches_reference'] for r in rows)
        log(f'Reference counts matching: {sum(r["flag_matches_reference"] for r in rows)}/{len(rows)}')
        status('Reference snapshot comparison','PASSED' if ok else 'REVIEW')
        if not ok and config.reference_policy=='strict':
            raise ValueError(f'{stage}: reference snapshot counts differ; use reference_policy="warn" for a structurally valid alternate release')
    return pd.DataFrame(rows,columns=['metric','observed','expected','delta','flag_matches_reference'])

def require_checks(checks):
    frame=pd.DataFrame(checks,columns=['check','observed','expected'])
    frame['flag_matches_target']=frame.observed.eq(frame.expected)
    ok=bool(frame.flag_matches_target.all())
    log(f'Structural checks passed: {int(frame.flag_matches_target.sum())}/{len(frame)}')
    for row in frame.loc[~frame.flag_matches_target].itertuples(index=False):
        log(f'Integrity violation — {row.check}: {row.observed:,} (required {row.expected:,})')
    status('Data check','PASSED' if ok else 'FAILED')
    if not ok: raise ValueError('Mandatory structural integrity checks failed')
    return frame
