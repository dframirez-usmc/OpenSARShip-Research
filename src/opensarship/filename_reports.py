"""Compact filename reports and local, checksum-verified pair review sheets."""
from pathlib import Path, PurePosixPath
from io import BytesIO
import hashlib
import re
import pandas as pd
from PIL import Image
from .runtime import progress
from .filenames import UINT8_FILENAME_PATTERN

REVIEW_CLASS='cross_representation_class_variation_preserve_labels'
REVIEW_CONTENT='jpeg_native_content_requires_review'


def enrich_audit(audit):
    audit=audit.astype(object).where(pd.notna(audit),'').copy()
    jpeg=audit.representation.eq('Standalone_Uint8')
    for k in range(1,5):
        audit[f'jpeg_integer_{k}']=''
    audit['filename_confidence']='not_applicable'
    changed=audit.original_relative_path.ne(audit.proposed_relative_path)
    audit.loc[changed,'filename_confidence']='formatting'
    inferred=audit.reasons.str.contains('verified_single_polarization',regex=False)
    audit.loc[inferred,'filename_confidence']='metadata_supported_inference'
    audit.loc[audit.status.eq('blocked'),'filename_confidence']='blocked'
    unapproved=audit.review_reasons.map(lambda x:bool(set(filter(None,x.split(';')))-{REVIEW_CLASS,REVIEW_CONTENT}))
    audit.loc[unapproved & ~audit.status.eq('blocked'),'filename_confidence']='requires_review'
    if 'metadata_link_status' not in audit:
        audit['metadata_link_status']=''
        audit.loc[jpeg,'metadata_link_status']='prior_audit_source_link'
    audit['association_confidence']='not_applicable'
    audit.loc[jpeg,'association_confidence']=audit.loc[jpeg,'content_status']
    for i,row in audit.loc[jpeg].iterrows():
        a=UINT8_FILENAME_PATTERN.fullmatch(PurePosixPath(row.original_filename).stem)
        b=UINT8_FILENAME_PATTERN.fullmatch(PurePosixPath(row.proposed_filename).stem)
        if not a or not b: raise ValueError('Unparseable JPEG filename in audit')
        for k in range(1,5):
            token=a[f'filename_int_{k}_raw']
            if token!=b[f'filename_int_{k}_raw']: raise ValueError('JPEG integer token changed')
            audit.at[i,f'jpeg_integer_{k}']=token
    sources=audit.loc[audit.original_image_id.ne('')].set_index('original_image_id',verify_integrity=True)
    audit['source_dataset_relative_path']=audit.original_source_image_id.map(sources.original_dataset_relative_path).fillna('')
    audit['proposed_source_dataset_relative_path']=audit.original_source_image_id.map(sources.proposed_dataset_relative_path).fillna('')
    audit['jpeg_review_cohort']=''
    native=jpeg&audit.content_status.eq('native_similarity_review')&audit.status.eq('review')
    audit.loc[native,'jpeg_review_cohort']='native_similarity_67'
    audit.loc[native & audit.review_reasons.str.contains(REVIEW_CONTENT,regex=False),'jpeg_review_cohort']='inferred_vv_30;native_similarity_67'
    return audit


COMPACT=['dataset','original_dataset_relative_path','proposed_dataset_relative_path','sha256','status','reasons','review_reasons','filename_confidence','association_confidence','metadata_link_status','observation_id','resolved_polarization','polarization_source']


def write_proposal_reports(audit,out):
    """Full gzip audit is authoritative; smaller CSVs are human review views."""
    audit=enrich_audit(audit)
    changed=audit.original_relative_path.ne(audit.proposed_relative_path)
    attention=changed|audit.status.isin(['review','blocked'])
    jpeg=audit.representation.eq('Standalone_Uint8')
    audit.to_csv(out/'filename_audit.csv.gz',index=False,encoding='utf-8-sig',compression='gzip')
    audit.loc[attention,COMPACT].to_csv(out/'filename_proposals.csv',index=False,encoding='utf-8-sig')
    audit.loc[attention & ~jpeg,COMPACT].to_csv(out/'filename_proposals_acquisition.csv',index=False,encoding='utf-8-sig')
    audit.loc[attention & jpeg,COMPACT+['jpeg_integer_'+str(i) for i in range(1,5)]+['jpeg_review_cohort','original_source_image_id','proposed_source_image_id','source_dataset_relative_path','proposed_source_dataset_relative_path']].to_csv(out/'filename_proposals_uint8_jpegs.csv',index=False,encoding='utf-8-sig')
    return audit


def verified_image(path, expected):
    if not re.fullmatch(r'[a-f0-9]{64}',expected): raise ValueError('Invalid expected hash')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected: raise ValueError(f'Image hash mismatch: {path}')
    with Image.open(BytesIO(raw)) as im:
        # Same 8-bit grayscale conversion used by redundancy stage. No per-image contrast stretch.
        return im.convert('L').copy()


def audit_path(root, rel):
    p=PurePosixPath(rel)
    if p.is_absolute() or '..' in p.parts or '\\' in rel or not p.parts:
        raise ValueError(f'Unsafe dataset path: {rel}')
    result=root.joinpath(*p.parts)
    if not result.resolve().is_relative_to(root.resolve()): raise ValueError('Path escapes dataset')
    return result


def render_jpeg_review(audit,dataset,out,*,rows_per_page=5):
    """Create two overlapping cohorts from filename audit, using real local pixels."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    if rows_per_page<1: raise ValueError('rows_per_page must be positive')
    audit=enrich_audit(audit)
    byid=audit.loc[audit.original_image_id.ne('')].set_index('original_image_id',verify_integrity=True)
    flagged=audit.loc[audit.jpeg_review_cohort.ne('')].copy()
    out.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for cohort in ('inferred_vv_30','native_similarity_67'):
        selected=flagged.loc[flagged.jpeg_review_cohort.str.contains(cohort,regex=False)].sort_values('original_relative_path')
        records=list(selected.itertuples(index=False))
        for first in progress(range(0,len(records),rows_per_page),desc=f'Render {cohort}'):
            batch=records[first:first+rows_per_page]
            fig,axes=plt.subplots(len(batch),2,figsize=(12,3.5*len(batch)),squeeze=False)
            for i,r in enumerate(batch):
                src=byid.loc[r.original_source_image_id]
                if src.observation_id!=r.observation_id or src.resolved_polarization!=r.resolved_polarization or src.representation!='Patch_Uint8':
                    raise ValueError('Source pair association mismatch')
                jpeg=verified_image(audit_path(dataset,r.original_dataset_relative_path),r.sha256)
                tif=verified_image(audit_path(dataset,src.original_dataset_relative_path),src.sha256)
                a,b=np.asarray(tif,dtype=np.float64),np.asarray(jpeg,dtype=np.float64)
                native=a.shape==b.shape
                mae=float(np.abs(a-b).mean()/255) if native else None
                pearson=float(np.corrcoef(a.ravel(),b.ravel())[0,1]) if native and a.size>1 and a.std()>0 and b.std()>0 else None
                for ax,im,label,name in [(axes[i,0],jpeg,'Standalone JPEG',r.original_filename),(axes[i,1],tif,'Associated Patch_Uint8',src.original_filename)]:
                    ax.imshow(np.asarray(im),cmap='gray',vmin=0,vmax=255,interpolation='nearest',aspect='equal')
                    ax.set_title(f'{label} • {im.width} × {im.height}\n{name}',fontsize=9)
                    ax.set_xlabel(f'{r.resolved_polarization} | {r.polarization_source}',fontsize=8)
                    ax.set_xticks([]); ax.set_yticks([])
                if native and mae is not None:
                    axes[i,1].set_xlabel(f'{r.resolved_polarization} | nMAE={mae:.4f} | r={pearson:.4f}' if pearson is not None else f'{r.resolved_polarization} | nMAE={mae:.4f} | r=NA',fontsize=8)
                axes[i,0].set_ylabel(f'Case {first+i+1}\n{r.observation_id.split("_x")[-1]}',fontsize=8)
                manifest.append(dict(cohort=cohort,case=first+i+1,page=first//rows_per_page+1,observation_id=r.observation_id,
                    jpeg_path=r.original_dataset_relative_path,source_path=src.original_dataset_relative_path,jpeg_sha256=r.sha256,source_sha256=src.sha256,
                    jpeg_width=jpeg.width,jpeg_height=jpeg.height,source_width=tif.width,source_height=tif.height,
                    polarization=r.resolved_polarization,polarization_source=r.polarization_source,content_status=r.content_status,normalized_mae=mae,pearson_r=pearson))
            fig.suptitle(f'{cohort} | page {first//rows_per_page+1} | common 0–255 grayscale',fontsize=13)
            fig.tight_layout(rect=(0,0,1,.98)); fig.savefig(out/f'{cohort}_page_{first//rows_per_page+1:02d}.png',dpi=160); plt.close(fig)
    pd.DataFrame(manifest).to_csv(out/'comparison_manifest.csv',index=False,encoding='utf-8-sig')
    return len(flagged)
