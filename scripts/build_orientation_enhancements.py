#!/usr/bin/env python3
"""Rebuild the offline, split-independent candidate orientation product."""
from pathlib import Path
from opensarship.orientation_enhancements import build_orientation

if __name__=="__main__":
    path,summary=build_orientation(Path(__file__).resolve().parents[1])
    print(path,summary)
