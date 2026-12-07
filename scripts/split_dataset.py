#!/usr/bin/env python3
"""Prepare/verify the canonical corpus and build the frozen research split."""
from pathlib import Path
from opensarship.preparation import split_dataset

if __name__ == '__main__':
    config,tables=split_dataset(Path(__file__).resolve().parents[1])
    print('Frozen benchmark:', config.output_root/'benchmark')
