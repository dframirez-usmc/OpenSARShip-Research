#!/usr/bin/env python3
"""Independently audit an exact, existing enhanced pipeline receipt (no rebuild)."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import uuid

from opensarship.benchmark_audit import audit
from opensarship.split_exports import read_json, write_json


def main():
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--receipt", required=True, type=Path, help="Exact dataset-pipeline.json from a successful enhanced run")
    p.add_argument("--compare", type=Path, help="Optional previous dataset-pipeline.json to compare fingerprints")
    p.add_argument("--field", default="marinetraffic_taxonomy_type")
    p.add_argument("--label", default="Cargo Barge")
    p.add_argument("--artifacts", type=Path, help="New report directory under reports/ (never overwrite)")
    p.add_argument("--output", type=Path, help="Optional additional local validation handoff JSON")
    a = p.parse_args()
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:8]
    output = a.artifacts or root/"reports/benchmark_audit"/name
    if a.output:
        from opensarship import acquisition as acq
        if a.output.exists() or not acq.resolved_within(a.output.resolve(), root/"reports"):
            p.error("--output must be a new JSON file under reports/")
    result = audit(root, read_json(a.receipt), output, field=a.field, label=a.label,
                   previous=read_json(a.compare) if a.compare else None)
    if a.output:
        a.output.parent.mkdir(parents=True, exist_ok=True)
        write_json(a.output, result)
    print("Benchmark audit PASSED")
    print("Report directory:", result["local"]["report_directory"], sep="\n")
    print("Class group diagnostic:", result["local"]["diagnostic"], sep="\n")
    for k,v in result["metrics"].items():
        print(f"{k.replace('_',' ').capitalize()}: {v:,}")
    if result["local"]["comparison"] is not None:
        status = "PASSED" if result["local"]["comparison"]["identical_digests"] and result["local"]["comparison"]["identical_metrics"] else "REVIEW"
        print(f"Prior receipt comparison: {status}")


if __name__ == "__main__":
    main()
