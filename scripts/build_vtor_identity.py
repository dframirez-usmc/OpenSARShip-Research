#!/usr/bin/env python3
"""Build candidate-only VTOR identity and spatiotemporal diagnostics."""
import argparse
from pathlib import Path
from opensarship import vtor, vtor_identity

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--enhancement-version",default="unsplit_v1")
    args=p.parse_args();root=Path(__file__).resolve().parents[1]
    vtor_identity.build(root,vtor.build(root,args.enhancement_version))
