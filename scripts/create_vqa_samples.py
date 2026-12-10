#!/usr/bin/env python3
"""Generate versioned SAR VQA Parquet datasets from independent TRAIN/TEST exports."""
import argparse
from pathlib import Path
from opensarship.split_exports import latest_partition
from opensarship.vqa import create_vqa_samples, REPRESENTATIONS, POLARIZATIONS

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input-dir",type=Path,help="Exact versioned input product (contains manifest.json)")
    p.add_argument("--split-version",default="v1",help="Resolve a unique input for this version")
    p.add_argument("--split",choices=("train","test","both"),default="both")
    p.add_argument("--representations",nargs="+",choices=REPRESENTATIONS,default=["Patch_Uint8"])
    p.add_argument("--polarizations",nargs="+",choices=POLARIZATIONS,default=list(POLARIZATIONS))
    p.add_argument("--include-recovered-train",action="store_true",help="Deprecated compatibility flag; completed labels now default in both partitions")
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    create_vqa_samples(root,a.input_dir or latest_partition(root,a.split_version),
                       splits=("train","test") if a.split=="both" else (a.split,),
                       representations=a.representations,polarizations=a.polarizations,
                       include_recovered_train=a.include_recovered_train)
