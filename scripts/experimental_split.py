#!/usr/bin/env python3
"""Partition an existing unsplit VQA export using reproducible leakage groups."""
import argparse
from pathlib import Path
from opensarship.dataset_model import split_vqa

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",type=Path,required=True,help="Exact verified enhanced model directory")
    p.add_argument("--vqa",type=Path,required=True,help="Exact completed unsplit VQA product directory")
    p.add_argument("--seed",type=int,default=42)
    p.add_argument("--test-fraction",type=float,default=.2)
    a=p.parse_args()
    print("Frozen VQA split:",split_vqa(Path(__file__).resolve().parents[1],a.model,a.vqa,
                                        seed=a.seed,test_fraction=a.test_fraction))
