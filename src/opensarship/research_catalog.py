"""Shared physical image eligibility for split and unsplit research products."""
import numpy as np
import pandas as pd

GROUPS=['canonical_observation_id','vessel_candidate_group_id','split_group_acquisition_id','split_group_vessel_id','split_group_id']

def mask(s):
    return s.fillna(False).astype(bool)

def numeric(s):
    a=pd.to_numeric(s,errors='coerce').to_numpy(dtype=float,na_value=np.nan)
    return pd.Series(np.where(np.isfinite(a),a,np.nan),index=s.index)

def research_image_catalog(D,M,C,exclusions,omission_images,CONFIG):
    quality=['image_width_px','image_height_px','image_area_px','image_channel_count','native_dtype','decode_status','layout_status','source_hash_status','flag_single_pixel','flag_tiny_image','flag_all_channels_constant','flag_all_zero','flag_gray_low_information','nonfinite_value_count','band_count_status']
    Q=C[['image_id','observation_id',*quality]].copy(); assert Q.set_index('image_id').observation_id.reindex(M.image_id).tolist()==M.observation_id.tolist()
    fields=['image_id','observation_id','dataset','source_dataset','scene_id','product_type','image_representation','resolved_polarization','relative_path','filepath','file_sha256','source_image_id','source_image_link_status','content_status']
    I=M[fields].merge(Q.drop(columns='observation_id'),on='image_id',validate='one_to_one')
    I=I.merge(D[['observation_id','flag_experiment_observation_usable',*GROUPS]],on='observation_id',validate='many_to_one')
    I['flag_image_usable']=I.decode_status.eq('ok')&I.source_hash_status.eq('match')&numeric(I.image_area_px).ge(CONFIG['min_image_area'])&~mask(I.flag_single_pixel)&~mask(I.flag_all_zero)&numeric(I.nonfinite_value_count).eq(0)&I.flag_experiment_observation_usable
    if CONFIG['exclude_constant_images']: I.flag_image_usable &= ~mask(I.flag_all_channels_constant)
    if CONFIG['exclude_gray_low_information']: I.flag_image_usable &= ~mask(I.flag_gray_low_information)
    I['flag_image_usable'] &= ~I.band_count_status.eq('review')
    I=I.merge(exclusions,on='image_id',validate='one_to_one')
    I['flag_image_usable'] &= ~I.flag_research_excluded
    I['flag_image_usable'] &= ~I.image_id.isin(omission_images)
    I['flag_jpeg_review']=I.image_representation.eq('Standalone_Uint8')&~I.content_status.isin(['exact_native_grayscale','high_native_similarity'])
    I['image_view']=I.image_representation+'|'+I.resolved_polarization.astype('string').fillna('native_multiband')
    return I
