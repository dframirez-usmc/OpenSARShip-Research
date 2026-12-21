#!/usr/bin/env python3
"""Generate unsplit SAR VQA records from an exact enhanced VTOR model."""
import argparse
from pathlib import Path
from opensarship.dataset_model import export_vqa
from opensarship.vqa import REPRESENTATIONS, POLARIZATIONS

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",type=Path,required=True,help="Exact verified enhanced model directory")
    p.add_argument("--representations",nargs="+",choices=REPRESENTATIONS,default=["Patch_Uint8"])
    p.add_argument("--polarizations",nargs="+",choices=POLARIZATIONS,default=list(POLARIZATIONS))
    a=p.parse_args()
    print(export_vqa(Path(__file__).resolve().parents[1],a.model,
                     representations=a.representations,polarizations=a.polarizations))
