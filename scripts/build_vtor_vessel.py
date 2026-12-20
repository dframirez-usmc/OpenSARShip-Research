"""Build the local vessel-centered extension from already verified VTOR products."""
import argparse
from pathlib import Path
from opensarship import vtor_vessel

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enhancement-version", default="unsplit_v1")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    parents = vtor_vessel.resolve(root, args.enhancement_version)
    print("Vessel product\n\n", vtor_vessel.build(root, parents), sep="")
