"""Build the canonical-only or enhanced VTOR model, without exporting VQA."""
import argparse
from pathlib import Path
from opensarship.dataset_model import run, MODES

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=MODES,default="enhanced")
    parser.add_argument("--enhancement-version",default="unsplit_v1")
    parser.add_argument("--workers",type=int,choices=range(1,9),default=4)
    args=parser.parse_args()
    print(run(Path(__file__).resolve().parents[1],mode=args.mode,catalog_only=True,
              enhancement_version=args.enhancement_version,workers=args.workers)["local"]["model"])
