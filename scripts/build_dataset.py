#!/usr/bin/env python3
"""Run the five-stage OpenSARShip v0.20 dataset pipeline from exact golden files."""
import argparse
from pathlib import Path
from opensarship.dataset_model import run, MODES
from opensarship.split_exports import write_json

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=MODES,default="enhanced",help="Canonical only, or canonical plus enhancements")
    p.add_argument("--catalog-only",action="store_true",help="Stop after verified model construction")
    p.add_argument("--skip-split",action="store_true",help="Stop after unsplit VQA export")
    p.add_argument("--seed",type=int,default=42)
    p.add_argument("--test-fraction",type=float,default=.2)
    p.add_argument("--workers",type=int,choices=range(1,9),default=4)
    p.add_argument("--enhancement-version",default="unsplit_v1")
    p.add_argument("--output",type=Path,help="Optional local JSON evidence receipt")
    a=p.parse_args()
    result=run(Path(__file__).resolve().parents[1],mode=a.mode,catalog_only=a.catalog_only,skip_split=a.skip_split,
               seed=a.seed,test_fraction=a.test_fraction,workers=a.workers,enhancement_version=a.enhancement_version)
    if a.output:
        a.output.parent.mkdir(parents=True,exist_ok=True)
        write_json(a.output,result)
    print("Verified dataset model:",result["local"]["model"],sep="\n")
    for name in ("canonical","enhanced","vqa","split"):
        if name in result["local"]:print(name+":",result["local"][name],sep="\n")
    print("Dataset pipeline PASSED")
    for key,value in result["metrics"].items():
        print(f"{key.replace('_',' ').capitalize()}: {value:,}")

if __name__=="__main__":
    main()
