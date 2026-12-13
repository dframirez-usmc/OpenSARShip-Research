"""Read-only report of a verified, already generated VQA product."""
from collections import Counter
from pathlib import Path
import tempfile
import pandas as pd
from . import acquisition as acq, vqa
from .pipeline import sha256_file
from .split_exports import digest, read_json, require, verify_manifest, write_json
from .report_guidance import write_report_guide

SCHEMA="opensarship-vqa-review-v1"
VERSION="0.2.0"

def resolve_vqa_product(root,inputs,exact=None):
    """Resolve one existing product with the exact input manifest; no generation."""
    inputs=Path(inputs)
    source=sha256_file(inputs/"manifest.json")
    if exact is not None:
        exact=Path(exact)
        manifest=verify_manifest(exact,vqa.SCHEMA)
        require(manifest["identity"]["input_manifest_sha256"]==source,"VQA input lineage differs")
        return exact
    matches=[]
    for directory in sorted((Path(root)/"outputs/vqa").glob("v*/*")):
        if not (directory/"manifest.json").is_file(): continue
        manifest=read_json(directory/"manifest.json")
        if manifest.get("schema")==vqa.SCHEMA and manifest["identity"].get("input_manifest_sha256")==source:
            matches.append(directory)
    require(len(matches)==1,f"Expected one existing VQA product matching this input (found {len(matches)}); use --vqa-dir to disambiguate")
    return matches[0]

def build_vqa_review(root,directory):
    import matplotlib
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    import pyarrow.parquet as pq
    directory=Path(directory);root=Path(root)
    m=verify_manifest(directory,vqa.SCHEMA)
    ident=m["identity"]
    parts=tuple(ident["splits"])
    mode=ident.get("input_mode","split")
    require(parts==("all",) if mode=="enhancements" else bool(parts) and set(parts)<={"train","test"},"Invalid VQA partitions")
    cover=read_json(directory/"coverage.json")
    require(set(cover)==set(parts)==set(m["counts"]),"VQA coverage partition mismatch")
    from . import curation_review
    identity={"curation_report_sha256":sha256_file(Path(curation_review.__file__)),"schema":SCHEMA,"version":VERSION,"vqa_manifest_sha256":sha256_file(directory/"manifest.json"),
              "input_manifest_sha256":ident["input_manifest_sha256"],"input_mode":mode,
              "enhancement_version":ident.get("enhancement_version"),"split_version":ident.get("split_version"),
              "partitions":list(parts),"generator_sha256":sha256_file(Path(__file__)),
              "report_guide_sha256":sha256_file(Path(__file__).with_name("report_guidance.py")),
              "matplotlib_version":matplotlib.__version__}
    parent=root/"reports/vqa_review"/("v"+VERSION);parent.mkdir(parents=True,exist_ok=True)
    dest=parent/digest(identity)
    if dest.exists():
        verify_manifest(dest,SCHEMA);return dest
    fields=[];provenance=[];skips=[];counts={}
    for part in parts:
        c=cover[part]
        require(c["readback_verified"] and c["possible_samples"]==c["samples"]+c["skipped_samples"],"VQA conservation differs")
        # Read just the scientific accounting columns, not the full nested samples.
        table=pq.read_table(directory/(part+".parquet"),columns=["split","source_field","provenance"])
        require(len(table)==c["samples"]==m["counts"][part]["samples"] and set(table["split"].to_pylist())=={part},"VQA readback population differs")
        actual=Counter(zip(table["source_field"].to_pylist(),table["provenance"].to_pylist()))
        require(set(field for field,_ in actual)<=set(c["fields"]),"Unrecognized VQA field")
        for field,stat in c["fields"].items():
            created=sum(n for (f,_),n in actual.items() if f==field)
            require(created==stat["created"] and stat["possible"]==created+sum(stat["skipped"].values()),"VQA field accounting differs")
            expected={k:n for k,n in stat["provenance"].items() if n}
            require(expected=={p:n for (f,p),n in actual.items() if f==field},"VQA provenance differs")
            fields.append({"partition":part,"source_field":field,"possible":stat["possible"],"created":created,"skipped":sum(stat["skipped"].values())})
            provenance.extend({"partition":part,"source_field":field,"provenance":p,"samples":n} for p,n in sorted(expected.items()))
            skips.extend({"partition":part,"source_field":field,"reason":p,"samples":n} for p,n in sorted(stat["skipped"].items()))
        require(sum(x["created"] for x in fields if x["partition"]==part)==len(table),"VQA field total differs")
        counts[part]={k:c[k] for k in ("samples","possible_samples","skipped_samples","selected_images","observations_with_samples")}
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=parent) as tmp:
        stage=Path(tmp)/"product";stage.mkdir()
        frame=pd.DataFrame(fields);frame.to_csv(stage/"field_coverage.csv",index=False)
        pd.DataFrame(provenance,columns=["partition","source_field","provenance","samples"]).to_csv(stage/"answer_provenance.csv",index=False)
        pd.DataFrame(skips,columns=["partition","source_field","reason","samples"]).to_csv(stage/"skip_reasons.csv",index=False)
        fig=Figure(figsize=(12,max(5,len(frame)/3)),layout="constrained");FigureCanvasAgg(fig)
        ax=fig.subplots()
        labels=[f"{r.partition.upper()} | {r.source_field}" for r in frame.itertuples()]
        ax.barh(labels,frame.created,label="Created")
        ax.barh(labels,frame.skipped,left=frame.created,label="Skipped")
        ax.invert_yaxis();ax.set(xlabel="Image/question pairs",title="VQA sample coverage by field and partition");ax.legend()
        fig.savefig(stage/"sample_coverage.png",dpi=180);fig.clear()
        curation_review.vqa_csv_figures(stage)
        write_json(stage/"summary.json",{"input_mode":mode,"counts":counts,"readback_verified":True})
        write_report_guide(stage,"vqa",identity)
        write_json(stage/"manifest.json",{"schema":SCHEMA,"identity":identity,"identity_sha256":dest.name,
            "files":{p.name:sha256_file(p) for p in stage.iterdir()}})
        acq.publish_directory(stage,dest)
    verify_manifest(dest,SCHEMA)
    return dest
