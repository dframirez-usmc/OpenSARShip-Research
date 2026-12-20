"""Report dispatch shared by CLI/notebooks; no MILP or label mutation."""
from pathlib import Path


def add_diagnostic_arguments(parser):
    group=parser.add_argument_group("Analytical report options (no new split)")
    group.add_argument("--diagnostic",choices=("geometry","angular","review","eligibility","population","vqa","vtor","vtor-identity","vtor-graph","vtor-vessel","all"),
                       help="Generate a report family, or all applicable families in dependency order")
    group.add_argument("--input-dir",type=Path,help="Exact existing serialized split or unsplit enhancement input")
    group.add_argument("--enhancement-version",help="Use current verified enhancements without TRAIN/TEST splitting")
    group.add_argument("--vqa-dir",type=Path,help="Exact existing VQA product; also includes VQA report in all mode")
    group.add_argument("--include-vqa",action="store_true",help="In all mode include a verified existing matching VQA product; never generates VQA samples")
    group.add_argument("--geometry-dir",type=Path,help="Exact existing geometry product for angular/review")
    group.add_argument("--split",choices=("train","test","both","all"),help="Review partition; defaults to TRAIN for split input, all for enhancement input")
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
    names=("input_dir","geometry_dir","split","enhancement_version","vqa_dir")
    return (review_options(args)
            or any(getattr(args,name,None) is not None for name in names)
            or getattr(args,"include_vqa",False))


def resolve_report_input(root,args,parser):
    from .split_exports import latest_partition, read_json
    enhancement=getattr(args,"enhancement_version",None)
    version=getattr(args,"split_version",None)
    if enhancement and (args.input_dir is not None or version is not None):
        parser.error("Choose --enhancement-version, --input-dir, or --split-version")
    if enhancement:
        if args.split not in (None,"all"):
            parser.error("Enhancement input has no TRAIN/TEST partition")
        from .unsplit_inputs import build_unsplit_inputs
        return build_unsplit_inputs(root,enhancement),"enhancements"
    if args.input_dir is not None:
        mode=read_json(args.input_dir/"manifest.json")["identity"].get("input_mode","split")
        if mode=="enhancements" and args.split not in (None,"all"):
            parser.error("Enhancement input has no TRAIN/TEST partition")
        if mode=="split" and args.split=="all":
            parser.error("Split input requires train, test or both")
        return args.input_dir,mode
    if args.split=="all":
        parser.error("--split all requires --enhancement-version or an unsplit --input-dir")
    return latest_partition(root,version or "v1"),"split"


def geometry_for_input(root,inputs,mode):
    if mode=="enhancements":
        from .unsplit_geometry_report import build_unsplit_geometry
        return build_unsplit_geometry(root,inputs)
    from .image_geometry import build_geometry
    return build_geometry(root,inputs)


def run_diagnostic(root,args,parser):
    from .image_geometry import build_geometry
    from .split_exports import latest_partition
    mode=args.diagnostic
    if mode=="all":
        return run_all_diagnostics(root,args,parser)
    split=args.split or "train"
    if getattr(args,"include_vqa",False) and mode!="all": parser.error("--include-vqa requires --diagnostic all")
    if getattr(args,"vqa_dir",None) is not None and mode!="vqa": parser.error("--vqa-dir requires --diagnostic vqa or all")
    if mode!="review" and review_options(args):
        parser.error("Sampling/grid options require --diagnostic review or all")
    if mode=="geometry" and (args.geometry_dir is not None or args.split is not None):
        parser.error("Geometry audit uses the entire frozen split")
    if mode=="angular" and split=="both":
        parser.error("Angular analysis requires one partition")
    if mode=="eligibility" and (args.split is not None or args.geometry_dir is not None):
        parser.error("Eligibility review covers the full corpus and both existing partitions")
    if mode=="vtor-vessel":
        if any(getattr(args, k, None) is not None for k in ("input_dir", "geometry_dir", "split", "split_version")):
            parser.error("VTOR vessel review requires existing unsplit VTOR parents")
        from . import vtor_vessel
        from .vtor_vessel_review import build_report
        parents = vtor_vessel.resolve(root, args.enhancement_version or "unsplit_v1")
        return build_report(root, vtor_vessel.build(root, parents), parents)
    if mode=="vtor-graph":
        if args.input_dir is not None or args.geometry_dir is not None or args.split is not None or getattr(args,"split_version",None) is not None:
            parser.error("VTOR graph uses verified pre-split structural and identity input")
        from . import vtor, vtor_identity, vtor_graph
        from .vtor_graph_review import build_report
        product=vtor.build(root,getattr(args,"enhancement_version",None) or "unsplit_v1")
        return build_report(root,vtor_graph.build(root,product,vtor_identity.build(root,product)))
    if mode=="vtor-identity":
        if args.input_dir is not None or args.geometry_dir is not None or args.split is not None or getattr(args,"split_version",None) is not None:
            parser.error("VTOR identity uses verified pre-split structural input")
        from . import vtor, vtor_identity
        from .vtor_identity_review import build_report
        product=vtor.build(root,getattr(args,"enhancement_version",None) or "unsplit_v1")
        return build_report(root,vtor_identity.build(root,product),product)
    if mode=="vtor":
        if args.input_dir is not None or args.geometry_dir is not None or args.split is not None or getattr(args,"split_version",None) is not None:
            parser.error("VTOR uses verified full pre-split ETL and Enhancements")
        from .vtor import build
        from .vtor_review import build_report
        return build_report(root,build(root,getattr(args,"enhancement_version",None) or "unsplit_v1"))
    if mode=="population":
        if args.input_dir is not None or args.geometry_dir is not None or args.split is not None:
            parser.error("Population report uses current pre-split Enhancements")
        from .population_review import build_population_review
        return build_population_review(root)
    if mode=="vqa":
        if args.geometry_dir is not None or args.split is not None:
            parser.error("VQA review covers the entire selected VQA product")
        from .vqa_review import build_vqa_review, resolve_vqa_product
        exact=getattr(args,"vqa_dir",None)
        if exact is not None and not (args.input_dir is not None or getattr(args,"enhancement_version",None) or getattr(args,"split_version",None)):
            return build_vqa_review(root,exact)
        inputs,_=resolve_report_input(root,args,parser)
        return build_vqa_review(root,resolve_vqa_product(root,inputs,exact))
    inputs,input_mode=resolve_report_input(root,args,parser)
    split="all" if input_mode=="enhancements" else split
    if mode=="eligibility":
        from .eligibility_review import build_eligibility_review
        return build_eligibility_review(root,inputs)
    geometry=args.geometry_dir or geometry_for_input(root,inputs,input_mode)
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
        per_page=2 if args.per_page is None else args.per_page,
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
    per_page=2 if args.per_page is None else args.per_page
    grid_m=100. if args.grid_m is None else args.grid_m
    seed=42 if args.seed is None else args.seed
    if not 1<=per_stratum<=20 or not 1<=per_page<=2:
        parser.error("--per-stratum must be 1–20 and --per-page must be 1–2")
    if not math.isfinite(grid_m) or grid_m<=0:
        parser.error("--grid-m must be finite and positive")
    if seed<0:
        parser.error("--seed must be nonnegative")
    inputs,input_mode=resolve_report_input(root,args,parser)
    parts=("all",) if input_mode=="enhancements" else (("train","test") if args.split=="both" else (args.split or "train",))
    vqa_dir=None
    if getattr(args,"include_vqa",False) or getattr(args,"vqa_dir",None) is not None:
        from .vqa_review import resolve_vqa_product
        vqa_dir=resolve_vqa_product(root,inputs,getattr(args,"vqa_dir",None))
    total=3+2*len(parts)+(vqa_dir is not None)
    results={}
    print(f"Generating {total} analytical reports from the selected input:\n{Path(inputs).resolve()}\n",flush=True)

    def run(name,fn,*pos,**kw):
        print(f"[{len(results)+1}/{total}] {name}",flush=True)
        path=Path(fn(*pos,**kw)).resolve()
        results[name]=path
        print(f"Report directory: {path}\n",flush=True)
        return path

    run("population",build_population_review,root)
    run("eligibility",build_eligibility_review,root,inputs)
    geometry=run("geometry",geometry_for_input,root,inputs,input_mode)
    for split in parts:
        run(f"angular-{split}",build_angular_analysis,root,inputs,geometry,split=split)
        run(f"review-{split}",create_review,root,inputs,geometry,split=split,
            seed=seed,per_stratum=per_stratum,per_page=per_page,grid_m=grid_m,
            review_mode=args.review_mode or "all",candidates_only=args.candidates_only,
            slc_ground_preview=args.slc_ground_preview)
    if vqa_dir is not None:
        from .vqa_review import build_vqa_review
        run("vqa",build_vqa_review,root,vqa_dir)
    return results
