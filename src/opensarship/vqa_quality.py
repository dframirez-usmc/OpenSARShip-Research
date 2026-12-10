"""Review-only geometry checks and exact observation/image coverage diagnostics."""
from collections import Counter,defaultdict
import math
from .split_exports import plain
from . import vqa

DIMENSIONS=("ais_length_m","ais_width_m","mt_length_overall_m","mt_width_extreme_m","sar_manual_length_m")
TONNAGE=("mt_gross_tonnage","mt_deadweight_t")

def geometry_review(row):
    values={f:vqa.static_answer(row,f)[0] for f in DIMENSIONS[:-1]}
    values[DIMENSIONS[-1]]=vqa.finite(row.get(DIMENSIONS[-1]))
    ratios={};flags=[]
    for l,w in ((DIMENSIONS[0],DIMENSIONS[1]),(DIMENSIONS[2],DIMENSIONS[3]),(DIMENSIONS[0],DIMENSIONS[3]),(DIMENSIONS[2],DIMENSIONS[1])):
        a,b=values[l],values[w]
        if a and b and a>0 and b>0:
            ratios[l+"_over_"+w]=a/b
            if a<b:flags.append(l+"_shorter_than_"+w)
    for a,b in ((DIMENSIONS[0],DIMENSIONS[2]),(DIMENSIONS[0],DIMENSIONS[4]),(DIMENSIONS[2],DIMENSIONS[4]),(DIMENSIONS[1],DIMENSIONS[3])):
        x,y=values[a],values[b]
        if x and y and x>0 and y>0:
            ratios[a+"_over_"+b]=x/y
            if max(x,y)/min(x,y)>1.5:flags.append(a+"_vs_"+b+"_ratio_gt_1_5")
    for field,limit in ((DIMENSIONS[0],500),(DIMENSIONS[2],500),(DIMENSIONS[1],100),(DIMENSIONS[3],100),(DIMENSIONS[4],500)):
        if values[field] is not None and values[field]>limit:flags.append(field+"_large_review")
    # Physical crop diagonal is a conditional sanity bound, never a length estimate.
    diagonal=None
    for im in row["image_records"]:
        g=im.get("geometry") or {}
        if im["benchmark"]["image_representation"]!="Patch_Uint8" or g.get("flag_nominal_coverage_assessable") is not True:continue
        x=vqa.finite(g.get("conditional_ground_range_coverage_m"));y=vqa.finite(g.get("conditional_azimuth_coverage_m"))
        if x and y and x>0 and y>0:
            diagonal=math.hypot(x,y);break
    if diagonal:
        for field,value in values.items():
            if value is not None and value>0:
                ratios[field+"_over_crop_diagonal"]=value/diagonal
                if value>1.25*diagonal:flags.append(field+"_exceeds_nominal_crop_diagonal_review")
    return {"observation_id":row["observation_id"],"split":row["split"],"values":values,
            "ratios":ratios,"nominal_crop_diagonal_m":diagonal,"review_flags":sorted(set(flags))}


def build_quality_reports(frames,representations,polarizations,omissions,*,include_geometry=True):
    geometry=[];ton=defaultdict(Counter);selected={};per_rep=defaultdict(Counter)
    for split,frame in frames.items():
        for raw in frame.to_dict("records"):
            row=plain(raw)
            if row["reconstruction_record"]["object_status"]!="ship_candidate_not_independently_verified":continue
            images=[im for im,why in vqa.select_images(row,representations,polarizations) if why is None]
            selected[row["observation_id"]]=len(images)
            if include_geometry:geometry.append(geometry_review(row))
            group=(split,str(row.get("dataset","unknown")),str(row.get("product_type","unknown")))
            c=ton[group];c["observations"]+=1;c["selected_images"]+=len(images)
            for field in TONNAGE:
                val,prov,_,_=vqa.static_answer(row,field)
                c[field+"_original_positive"]+=int((vqa.finite(row.get(field)) or 0)>0)
                entry=row["reconstruction_record"]["static_attributes"].get(field,{})
                c[field+"_raw_present"]+=int(entry.get("raw_xml") is not None)
                c[field+"_completed_available"]+=int(val is not None)
                c[field+"_recovered"]+=int(prov=="same_vessel_observed_donors")
                c[field+"_selected_image_answers"]+=len(images) if val is not None else 0
                status=str(entry.get("normalization_status") or "unavailable")
                c[field+"_normalization_"+status]+=1
            for im in row["image_records"]:
                b=im["benchmark"]
                if b.get("flag_image_usable") is not True:continue
                rc=per_rep[(*group,b["image_representation"])]
                rc["eligible_images"]+=1
                for field in TONNAGE:
                    rc[field+"_available"]+=int(vqa.static_answer(row,field)[0] is not None)
    detail=[]
    for row in omissions:
        n=selected[row["observation_id"]]
        detail.append({**row,"selected_image_count":n,"suppressed_image_question_pairs":n,
                       "legacy_observed_only_suppressed_pairs":n if row["original_provenance"]=="observed_source" else 0})
    return {"policy":"review only; no numerical imputation or exclusion from these flags",
            "thresholds":{"cross_source_ratio":1.5,"length_review_m":500,"width_review_m":100,"crop_diagonal_factor":1.25},
            "counts":dict(Counter(f for row in geometry for f in row["review_flags"])),
            "observations":geometry},{"observation_groups":[{"split":s,"dataset":d,"product_type":p,**dict(c)} for (s,d,p),c in sorted(ton.items())],
               "eligible_images_by_representation":[{"split":s,"dataset":d,"product_type":p,"representation":r,**dict(c)} for (s,d,p,r),c in sorted(per_rep.items())]},detail
