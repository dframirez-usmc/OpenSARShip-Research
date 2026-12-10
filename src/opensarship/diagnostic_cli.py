"""Report dispatch shared by CLI/notebooks; no MILP or label mutation."""
from pathlib import Path


def add_diagnostic_arguments(parser):
    group=parser.add_argument_group("Analytical report options (no new split)")
    group.add_argument("--diagnostic",choices=("geometry","angular","review","eligibility","population","all"),
                       help="Generate one report family, or all five in dependency order")
    group.add_argument("--input-dir",type=Path,help="Exact existing serialized split directory")
    group.add_argument("--geometry-dir",type=Path,help="Exact existing geometry product for angular/review")
    group.add_argument("--split",choices=("train","test","both"),help="Review partition; defaults to TRAIN")
    group.add_argument("--seed",type=int)
    group.add_argument("--per-stratum",type=int,help="Sample up to N distinct observations per populated product/polarization/representation/format/orbit/source/geometry stratum (one image each)")
    group.add_argument("--per-page",type=int)
    group.add_argument("--review-mode",choices=("all","aligned","reversed","quarantine"))
    group.add_argument("--grid-m",type=float)
    group.add_argument("--candidates-only",action="store_true")
    group.add_argument("--slc-ground-preview",action="store_true")


def review_options(args):
    return (any(v is not None for v in (args.seed,args.per_stratum,args.per_page,args.review_mode,args.grid_m))
            or args.candidates_only or args.slc_ground_preview)


def has_diagnostic_options(args):
    return (review_options(args) or any(v is not None for v in
            (args.input_dir,args.geometry_dir,args.split)))


def run_diagnostic(root,args,parser):
    from .image_geometry import build_geometry
    from .split_exports import latest_partition
    mode=args.diagnostic
    if mode=="all":
        return run_all_diagnostics(root,args,parser)
    split=args.split or "train"
    if mode!="review" and review_options(args):
        parser.error("Sampling/grid options require --diagnostic review or all")
    if mode=="geometry" and (args.geometry_dir is not None or args.split is not None):
        parser.error("Geometry audit uses the entire frozen split")
    if mode=="angular" and split=="both":
        parser.error("Angular analysis requires one partition")
    if mode=="eligibility" and (args.split is not None or args.geometry_dir is not None):
        parser.error("Eligibility review covers the full corpus and both existing partitions")
    if mode=="population":
        if args.input_dir is not None or args.geometry_dir is not None or args.split is not None:
            parser.error("Population report uses current pre-split Enhancements")
        from .population_review import build_population_review
        return build_population_review(root)
    inputs=args.input_dir or latest_partition(root,args.split_version)
    if mode=="eligibility":
        from .eligibility_review import build_eligibility_review
        return build_eligibility_review(root,inputs)
    geometry=args.geometry_dir or build_geometry(root,inputs)
    if mode=="geometry":
        print("Geometry product:",geometry)
        return geometry
    if mode=="angular":
        from .angular_analysis import build_angular_analysis
        return build_angular_analysis(root,inputs,geometry,split=split)
    from .geometry_review import create_review
    return create_review(root,inputs,geometry,split=split,
        seed=42 if args.seed is None else args.seed,
        per_stratum=1 if args.per_stratum is None else args.per_stratum,
        per_page=3 if args.per_page is None else args.per_page,
        grid_m=100. if args.grid_m is None else args.grid_m,
        review_mode=args.review_mode or "all",candidates_only=args.candidates_only,
        slc_ground_preview=args.slc_ground_preview)


def run_all_diagnostics(root,args,parser):
    """Run every report family using one resolved split and shared geometry.

    Default to TRAIN for partition-specific reviews, as for individual commands.
    Explicit both produces separate TRAIN and TEST angular and visual reports.
    No dataset construction, split solving, annotation updates or publication.
    """
    from .split_exports import latest_partition
    from .population_review import build_population_review
    from .eligibility_review import build_eligibility_review
    from .image_geometry import build_geometry
    from .angular_analysis import build_angular_analysis
    from .geometry_review import create_review
    import math

    if args.geometry_dir is not None:
        parser.error("All reports builds or verifies geometry from the selected split; omit --geometry-dir")
    # Reject invalid visual options before performing any report work.
    per_stratum=1 if args.per_stratum is None else args.per_stratum
    per_page=3 if args.per_page is None else args.per_page
    grid_m=100. if args.grid_m is None else args.grid_m
    seed=42 if args.seed is None else args.seed
    if not 1<=per_stratum<=20 or not 1<=per_page<=6:
        parser.error("--per-stratum must be 1–20 and --per-page must be 1–6")
    if not math.isfinite(grid_m) or grid_m<=0:
        parser.error("--grid-m must be finite and positive")
    if seed<0:
        parser.error("--seed must be nonnegative")
    inputs=args.input_dir or latest_partition(root,args.split_version)
    parts=("train","test") if args.split=="both" else (args.split or "train",)
    total=3+2*len(parts)
    results={}
    print(f"Generating {total} analytical reports from the current enhancements and selected split:\n\n{Path(inputs).resolve()}\n",flush=True)

    def run(name,fn,*pos,**kw):
        print(f"[{len(results)+1}/{total}] {name}",flush=True)
        path=Path(fn(*pos,**kw)).resolve()
        results[name]=path
        print(f"Report directory:\n\n{path}\n",flush=True)
        return path

    run("population",build_population_review,root)
    run("eligibility",build_eligibility_review,root,inputs)
    geometry=run("geometry",build_geometry,root,inputs)
    for split in parts:
        run(f"angular-{split}",build_angular_analysis,root,inputs,geometry,split=split)
        run(f"review-{split}",create_review,root,inputs,geometry,split=split,
            seed=seed,per_stratum=per_stratum,per_page=per_page,grid_m=grid_m,
            review_mode=args.review_mode or "all",candidates_only=args.candidates_only,
            slc_ground_preview=args.slc_ground_preview)
    return results
