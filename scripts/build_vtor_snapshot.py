"""Build an independent VTOR candidate from the finalized dataset, offline."""
import argparse
from pathlib import Path
from opensarship.vtor_build import build

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enhancement-version", default="unsplit_v1")
    args = parser.parse_args()
    print(build(Path(__file__).resolve().parents[1], args.enhancement_version))
