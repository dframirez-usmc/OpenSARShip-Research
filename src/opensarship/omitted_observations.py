"""Versioned upstream experimental omissions; never delete physical source data."""
from collections import Counter
from pathlib import Path
import tempfile
import pandas as pd
from . import acquisition as acq
from .pipeline import load_tables, _verify_checkpoint, sha256_file
from .split_exports import plain, digest, require, verify_manifest, write_json, read_json

VERSION="0.2.0"
SCHEMA="opensarship-omissions-v2"
SOURCES=("ais","marinetraffic")
OBS_REASONS=("non_vessel_or_ambiguous","identity_conflict","canonical_component_conflict",
             "native_patch_quality","singleton_ais_type","singleton_marinetraffic_type")
IMAGE_REASONS=("omitted_observation","patch_rgb_mothballed","source_research_exclusion")
POLICY={"singleton_minimum":2,"singleton_count_basis":"completed fine-grained taxonomy type, per source, observation count, after quality omissions; observed, recovered and inferred equally weighted",
        "singleton_rule":"both known types singleton","missing_type":"not a singleton; retain subject to quality gates",
        "identity_conflict":"quarantine observation; not proof of wrong AIS match",
        "orientation_conflict":"directional labels only","mothballed_representations":["Patch_RGB"]}


def completed_type(row,source):
    value=plain(row.get(source+"_taxonomy_type"))
    return value if isinstance(value,str) and value.strip() else None


def classify(observations,taxonomy,reconstruction,images,image_eligibility):
    """Omit only dual singletons after conservative quality gates."""
    o={r["observation_id"]:plain(r) for r in observations.to_dict("records")}
    t={r["observation_id"]:plain(r) for r in taxonomy.to_dict("records")}
    rec={r["observation_id"]:plain(r) for r in reconstruction.to_dict("records")}
    require(len(o)==len(observations) and len(t)==len(taxonomy) and len(rec)==len(reconstruction) and set(o)==set(t)==set(rec),"Omission observation coverage differs")
    reasons={k:[] for k in o}
    types={k:{s:completed_type(t[k],s) for s in SOURCES} for k in o}
    for k,row in o.items():
        x=rec[k]
        if x["object_status"]!="ship_candidate_not_independently_verified": reasons[k].append("non_vessel_or_ambiguous")
        if row.get("flag_identity_conflict") is True: reasons[k].append("identity_conflict")
        if row.get("flag_canonical_component_conflict") is True: reasons[k].append("canonical_component_conflict")
        if x["native_patch_candidate"] is not True: reasons[k].append("native_patch_quality")
    eligible={k for k in o if not reasons[k]}
    before={s:Counter(types[k][s] for k in eligible if types[k][s] is not None) for s in SOURCES}
    remove={k for k in eligible if all(types[k][s] is not None and before[s][types[k][s]]==1 for s in SOURCES)}
    for k in sorted(remove):
        reasons[k].extend("singleton_"+s+"_type" for s in SOURCES)
    eligible.difference_update(remove)
    rounds=int(bool(remove))
    support={s:Counter(types[k][s] for k in eligible if types[k][s] is not None) for s in SOURCES}
    require(not any(all(types[k][s] is not None and support[s][types[k][s]]==1 for s in SOURCES) for k in eligible),"Remaining dual singleton")
    require(all(n==before[s][label] for s in SOURCES for label,n in support[s].items()),"Singleton removal altered retained support")
    obs_rows=[{"observation_id":k,"flag_observation_omitted":bool(reasons[k]),"omission_reasons":reasons[k],
               "singleton_iteration":1 if k in remove else None,
               **{s+"_completed_type":types[k][s] for s in SOURCES},
               **{s+"_taxonomy_provenance":plain(t[k].get(s+"_taxonomy_provenance")) for s in SOURCES},
               **{s+"_type_support_before":before[s].get(types[k][s],0) if types[k][s] is not None else None for s in SOURCES},
               **{s+"_type_support_after":support[s].get(types[k][s],0) if types[k][s] is not None else None for s in SOURCES}} for k in sorted(o)]
    quality={r["image_id"]:plain(r) for r in image_eligibility.to_dict("records")}
    require(images.image_id.is_unique and len(quality)==len(image_eligibility) and set(images.image_id)==set(quality),"Omission image coverage differs")
    image_rows=[]
    for r in images.to_dict("records"):
        k=r["observation_id"];iid=r["image_id"];why=[]
        require(k in o,"Unknown image observation")
        if reasons[k]: why.append("omitted_observation")
        if r["image_representation"] in POLICY["mothballed_representations"]: why.append("patch_rgb_mothballed")
        if quality[iid]["flag_research_excluded"]: why.append("source_research_exclusion")
        image_rows.append({"image_id":iid,"observation_id":k,"representation":r["image_representation"],
                           "flag_image_omitted":bool(why),"omission_reasons":why,
                           "source_research_exclusion_reason":quality[iid].get("research_exclusion_reason")})
    counts=Counter(v for row in obs_rows for v in row["omission_reasons"])
    image_counts=Counter(v for row in image_rows for v in row["omission_reasons"])
    summary={"observations":len(obs_rows),"images":len(image_rows),"omitted_observations":len(o)-len(eligible),
             "retained_observations":len(eligible),"omitted_images":sum(r["flag_image_omitted"] for r in image_rows),
             "retained_images":sum(not r["flag_image_omitted"] for r in image_rows),"singleton_rounds":rounds,
             "observation_reason_counts":dict(counts),"image_reason_counts":dict(image_counts),
             "source_type_support_before":{s:dict(before[s]) for s in SOURCES},
             "source_type_support_after":{s:dict(support[s]) for s in SOURCES}}
    return obs_rows,image_rows,summary


def identity(root,cfg):
    from . import source_taxonomies as tax, observation_reconstruction as rec
    from .preparation import REFERENCE
    return {"schema":SCHEMA,"version":VERSION,"policy":POLICY,"generator_sha256":sha256_file(Path(__file__)),
            "reference_sha256":sha256_file(root/REFERENCE),
            "phase7_sha256":_verify_checkpoint(cfg,7)["checkpoint_sha256"],
            "phase8_sha256":_verify_checkpoint(cfg,8)["checkpoint_sha256"],
            "taxonomy_manifest_sha256":sha256_file(root/"enhancements/metadata/vessel_taxonomy"/("v"+tax.VERSION)/"manifest.json"),
            "reconstruction_manifest_sha256":sha256_file(root/"enhancements/metadata/observation_reconstruction"/("v"+rec.VERSION)/"manifest.json")}


def product_path(root,cfg):
    root=Path(root);i=identity(root,cfg)
    return root/"enhancements/metadata/omitted_observations"/("v"+VERSION)/digest(i),i


def load_omissions(root,cfg):
    path,_=product_path(root,cfg)
    require(path.is_dir(),"Current omissions missing; run build_enhancements.py")
    manifest=verify_manifest(path,SCHEMA)
    obs=pd.read_parquet(path/"observation_eligibility.parquet")
    images=pd.read_parquet(path/"image_eligibility.parquet")
    require(obs.observation_id.is_unique and images.image_id.is_unique and set(images.observation_id)==set(obs.observation_id),"Omission identity mismatch")
    require(len(obs)==manifest["observations"] and len(images)==manifest["images"],"Omission population mismatch")
    require(not obs.flag_observation_omitted.isna().any() and not images.flag_image_omitted.isna().any(),"Missing omission flags")
    return path,obs,images


def build_omissions(root):
    from .preparation import latest_prepared
    from .source_taxonomies import load_vessel_taxonomy_labels
    from .observation_reconstruction import load_observation_reconstruction
    root=Path(root).resolve();cfg,_,_=latest_prepared(root)
    dest,i=product_path(root,cfg)
    if dest.exists():
        load_omissions(root,cfg);return dest,read_json(dest/"summary.json")
    t=load_tables(cfg,7,["df_compiled","df_compiled_images"])
    q=load_tables(cfg,8,["df_image_research_eligibility"])["df_image_research_eligibility"]
    rows,images,summary=classify(t["df_compiled"],load_vessel_taxonomy_labels(root),load_observation_reconstruction(root),t["df_compiled_images"],q)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=dest.parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        pd.DataFrame(rows).to_parquet(stage/"observation_eligibility.parquet",index=False)
        pd.DataFrame(images).to_parquet(stage/"image_eligibility.parquet",index=False)
        pd.DataFrame([r for r in rows if r["flag_observation_omitted"]],columns=list(rows[0])).to_csv(stage/"omitted_observations.csv",index=False)
        write_json(stage/"summary.json",summary);write_json(stage/"policy.json",POLICY)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":i,"identity_sha256":dest.name,
                   "observations":len(rows),"images":len(images),"files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    load_omissions(root,cfg)
    print("Omission summary:",{k:v for k,v in summary.items() if not k.startswith("source_type_support")},flush=True)
    return dest,summary
