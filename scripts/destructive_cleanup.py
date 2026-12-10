#!/usr/bin/env python3
"""Preview or explicitly delete regenerable local research products.

Preserve dataset, archives, active preparation checkpoints and audit.
Close notebooks and stop all other pipeline processes before applying.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def plain_path(path):
    s=path.lstat()
    if path.is_symlink() or getattr(s,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",1024):
        raise ValueError(f"Refusing symbolic link or reparse point: {path}")
    if not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)):
        raise ValueError(f"Refusing special file: {path}")


def validate_tree(root,path):
    if not path.is_relative_to(root) or path==root: raise ValueError("Unsafe cleanup target")
    for parent in (*reversed(path.parents),path):
        if parent==root or parent.is_relative_to(root): plain_path(parent)
    if path.is_dir():
        for folder,dirs,files in os.walk(path,followlinks=False):
            for name in dirs+files: plain_path(Path(folder)/name)


def active_preparation(root):
    pointer=root/"enhancements/outputs/latest_prepared.json"
    if not pointer.is_file(): raise ValueError("No active preparation pointer; do not clean prepared outputs")
    validate_tree(root,pointer)
    d=json.loads(pointer.read_text(encoding="utf-8"))
    if not d.get("complete"): raise ValueError("Preparation is incomplete")
    paths=[]
    for key,parent in (("output_root","enhancements/outputs/prepared"),("audit_root","reports/preparation")):
        relative=Path(d[key])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid active preparation {key}")
        p=root/relative;base=root/parent
        # Current setup writes reports/preparation/run-*/final_audit.
        # Preserve the whole enclosing run; also accept legacy direct audit roots.
        run=p.parent if key=="audit_root" and p.name=="final_audit" else p
        if run.parent!=base or not run.name.startswith("run-") or not p.is_dir() or p.resolve()!=p:
            raise ValueError(f"Invalid active preparation {key}: {relative}")
        for ancestor in (*reversed(p.parents),p):
            if ancestor==root or ancestor.is_relative_to(root): plain_path(ancestor)
        paths.append(run)
    return paths


def plan(root,scope,*,prune_prepared=False):
    root=Path(root).resolve()
    for name in ("setup_work","fix_work","rename_work","prepare_work","reports/validation/.run_lock"):
        p=root/name
        if p.exists() or p.is_symlink(): raise ValueError(f"Active or incomplete operation: {p}")
    active,audit=active_preparation(root)
    targets=[]
    def add(p):
        if p.exists() or p.is_symlink(): targets.append(p)
    # Report families are explicitly allowlisted. Never delete preparation audit.
    for family in ("validation","geometry_review","angular_analysis","eligibility_review","population_review","geometry_analysis","vqa_review"):
        add(root/"reports"/family)
    if scope!="reports":
        # Developmental downstream products are regenerable. Never target outputs/README.md.
        for name in ("enhancements/tasks","enhancements/vqa_inputs","outputs/experimental_split","outputs/vqa"):
            add(root/name)
        # Remove legacy benchmark locks, checkpoints, visualizations and embedded reports,
        # but retain prepared Phase 2–9 and the current pointer.
        for base in (root/"enhancements/outputs/prepared",root/"outputs/prepared"):
            if base.is_dir():
                for run in sorted(base.glob("run-*")):
                    for name in ("benchmark","benchmark_versions","visualization","visualization_versions"):
                        add(run/name)
        if scope=="enhancements": add(root/"enhancements/metadata")
    if prune_prepared:
        if scope=="reports": raise ValueError("Pruning prepared runs requires downstream or enhancements scope")
        # Only inactive current-layout runs/audits are candidates.
        for base,keep in ((root/"enhancements/outputs/prepared",active),(root/"reports/preparation",audit)):
            for p in sorted(base.glob("run-*")):
                if p!=keep: add(p)
    # Parent targets supersede child targets.
    unique=[]
    for p in sorted(set(targets),key=lambda x:(len(x.parts),str(x))):
        if not any(p.is_relative_to(q) for q in unique): unique.append(p)
    for p in unique: validate_tree(root,p)
    return unique


def inventory(root,targets):
    """List every file and directory, with size and mtime for confirmation checks."""
    entries=[]
    for target in targets:
        validate_tree(root,target)
        paths=[target]
        if target.is_dir():
            for folder,dirs,files in os.walk(target,followlinks=False):
                paths.extend(Path(folder)/name for name in sorted(dirs+files))
        for path in sorted(paths):
            plain_path(path)
            s=path.lstat()
            entries.append((path.relative_to(root).as_posix(),stat.S_ISDIR(s.st_mode),
                            0 if stat.S_ISDIR(s.st_mode) else s.st_size,s.st_mtime_ns))
    return entries


def check_tracked(root,targets):
    tracked=subprocess.check_output(["git","ls-files","-z"],cwd=root).decode("utf-8").split("\0")
    for name in tracked:
        if name and any((root/name).is_relative_to(p) for p in targets):
            raise ValueError(f"Refusing to delete tracked file: {name}")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scope",choices=("reports","downstream","enhancements"),default="downstream",
                   help="reports only; downstream developmental split/VQA/reports; or also all supplementary metadata")
    p.add_argument("--prune-prepared",action="store_true",help="Also delete inactive prepared runs/audits; preserve active Phase 2–9")
    p.add_argument("--apply",action="store_true",help="Actually delete listed paths; otherwise preview")
    a=p.parse_args();root=ROOT.resolve()
    targets=plan(root,a.scope,prune_prepared=a.prune_prepared);check_tracked(root,targets)
    print("PRESERVED: dataset/, downloads/, active prepared ETL and preparation audit, source code, Git, archived/ and unknown paths.")
    entries=inventory(root,targets)
    for name,is_dir,size,_ in entries:
        print("DELETE" if a.apply else "WOULD DELETE",name+("/" if is_dir else ""),"" if is_dir else f"({size:,} bytes)")
    count=sum(not e[1] for e in entries)
    size=sum(e[2] for e in entries)
    print(f"{len(targets)} deletion roots; {count:,} files; {len(entries)-count:,} directories; {size:,} bytes ({size/1024**3:.3f} GiB).")
    if not a.apply or not targets: return
    if input("Permanently delete the listed local products? Type DELETE to continue: ")!="DELETE":
        print("Cancelled; nothing deleted.");return
    # Recheck the whole plan after confirmation. No wildcard or external paths.
    if targets!=plan(root,a.scope,prune_prepared=a.prune_prepared): raise ValueError("Cleanup plan changed; rerun preview")
    check_tracked(root,targets)
    if entries!=inventory(root,targets): raise ValueError("Cleanup file inventory changed; rerun preview")
    for path in targets:
        validate_tree(root,path)
        if path.is_dir(): shutil.rmtree(path)
        else: path.unlink()
        print("REMOVED",path.relative_to(root),flush=True)

if __name__=="__main__": main()
