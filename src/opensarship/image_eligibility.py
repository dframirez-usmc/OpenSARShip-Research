"""Research-use exclusions, separate from the immutable physical catalog."""
import pandas as pd


def image_eligibility(images, characteristics):
    cols=['image_id','decode_status','source_hash_status','image_area_px','flag_gray_low_information']
    if images.image_id.duplicated().any() or characteristics.image_id.duplicated().any():
        raise ValueError('Duplicate image IDs')
    if set(images.image_id)!=set(characteristics.image_id):
        raise ValueError('Characterization does not cover catalog')
    data=images[['image_id','observation_id','image_representation','source_image_id','resolved_polarization','content_status','source_image_link_status']].merge(characteristics[cols],on='image_id',validate='one_to_one')
    source=data.set_index('image_id')
    if not data.source_image_id.isin(source.index).all():
        raise ValueError('Missing source image record')
    jpeg=data.image_representation.eq('Standalone_Uint8')
    low=jpeg & data.content_status.eq('low_information')
    alternate=(data.source_image_id.map(source.image_representation).eq('Patch_Uint8') &
               data.source_image_id.map(source.observation_id).eq(data.observation_id) &
               data.source_image_id.map(source.resolved_polarization).eq(data.resolved_polarization) &
               data.source_image_id.map(source.decode_status).eq('ok') &
               data.source_image_id.map(source.source_hash_status).eq('match') &
               pd.to_numeric(data.source_image_id.map(source.image_area_px),errors='coerce').ge(16) &
               data.source_image_id.map(source.flag_gray_low_information).eq(False) &
               data.source_image_link_status.eq('metadata_supported_candidate'))
    alternate=alternate.fillna(False)
    shape=jpeg & data.content_status.eq('shape_mismatch_review')
    reason=pd.Series('',index=data.index,dtype='object')
    reason.loc[low]='low_information_jpeg'
    reason.loc[pd.to_numeric(data.image_area_px,errors='coerce').eq(1)]='single_pixel_image'
    # Shape alone is not a quality failure. Retain alternate crops and their source links.
    reason.loc[~data.decode_status.eq('ok').fillna(False)]='image_decode_failed'
    reason.loc[~data.source_hash_status.eq('match').fillna(False)]='source_hash_not_verified'
    review=shape & ~alternate
    return pd.DataFrame({'image_id':data.image_id,'flag_research_excluded':reason.ne(''),
                         'research_exclusion_reason':reason,'flag_shape_mismatch_no_valid_alternate':review,
                         'alternate_source_image_id':data.source_image_id.where(shape & alternate,'')})
