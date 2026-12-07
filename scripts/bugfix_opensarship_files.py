#!/usr/bin/env python3
"""Diagnostic entry point; normal users should run setup_data.py."""
from pathlib import Path
import sys
from opensarship.structural_repair import main
if __name__ == '__main__':
    raise SystemExit(main(['--root', str(Path(__file__).resolve().parents[1]), *sys.argv[1:]]))
