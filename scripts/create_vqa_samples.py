#!/usr/bin/env python3
"""Generate versioned SAR VQA Parquet datasets from VTOR or TRAIN/TEST exports."""
import argparse
from pathlib import Path
from opensarship.split_exports import latest_partition
from opensarship.vqa import create_vqa_samples, REPRESENTATIONS, POLARIZATIONS

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    source=p.add_mutually_exclusive_group()
    source.add_argument("--input-dir",type=Path,help="Exact versioned input product (contains manifest.json)")
    source.add_argument("--split-version",help="Resolve a unique split input (default v1)")
    source.add_argument("--enhancement-version",help="Generate unsplit VQA from current verified enhancements")
    source.add_argument("--vtor", action="store_true", help="Use the latest successful unsplit VTOR rebuild")
    source.add_argument("--rebuild-run", help="Use this exact successful unsplit VTOR rebuild")
    p.add_argument("--split",choices=("train","test","both","all"),default=None)
    p.add_argument("--representations",nargs="+",choices=REPRESENTATIONS,default=["Patch_Uint8"])
    p.add_argument("--polarizations",nargs="+",choices=POLARIZATIONS,default=list(POLARIZATIONS))
    p.add_argument("--include-recovered-train",action="store_true",help="Deprecated compatibility flag; completed labels now default in both partitions")
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    if a.vtor or a.rebuild_run is not None:
        if a.split not in (None, "all"): p.error("VTOR input is unsplit")
        from opensarship.vtor_queries import Catalog
        catalog = Catalog.from_rebuild(root, a.rebuild_run)
        print("Verified VTOR rebuild", catalog.run_id)
        inputs = catalog.paths["measurements"]
        splits = ("all",)
    elif a.enhancement_version:
        if a.split not in (None,"all"): p.error("Enhancement input is unsplit")
        from opensarship.unsplit_inputs import build_unsplit_inputs
        inputs=build_unsplit_inputs(root,a.enhancement_version)
        splits=("all",)
    else:
        inputs=a.input_dir or latest_partition(root,a.split_version or "v1")
        from opensarship.split_exports import read_json
        mode=read_json(inputs/"manifest.json")["identity"].get("input_mode","split")
        if mode=="enhancements":
            if a.split not in (None,"all"): p.error("Enhancement input is unsplit")
            splits=("all",)
        else:
            if a.split=="all": p.error("Split input requires train, test or both")
            splits=("train","test") if a.split in (None,"both") else (a.split,)
    create_vqa_samples(root,inputs,
                       splits=splits,
                       representations=a.representations,polarizations=a.polarizations,
                       include_recovered_train=a.include_recovered_train)
