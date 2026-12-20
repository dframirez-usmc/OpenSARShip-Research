#!/usr/bin/env python3
"""Build the Parquet-backed VTOR graph and evidence-resolution proposals."""
import argparse
from pathlib import Path
from opensarship import vtor, vtor_identity, vtor_graph

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhancement-version", default="unsplit_v1")
    args = p.parse_args()
    root = Path(__file__).resolve().parents[1]
    structural = vtor.build(root, args.enhancement_version)
    identity = vtor_identity.build(root, structural)
    vtor_graph.build(root, structural, identity)
