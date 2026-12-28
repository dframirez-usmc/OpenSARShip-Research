"""Allowlisted validation workflow grammar shared by runner and publisher.

No profile text is evaluated or passed as a shell command.
"""
VTOR_PROFILES = ("vtor-rebuild",)
ENHANCEMENT_CHECKS = ("ground-plane", "ground-plane-quality", "directional-recovery",
                      "vtor", "vtor-identity", "vtor-graph", "vtor-vessel", *VTOR_PROFILES)
PROFILES = ("dataset-pipeline", "sentinel1-acquisition", "ossdd", "ossdd-vtor", "ossdd-association", "ossdd-geometry", "ossdd-metadata", "ossdd-review", "ossdd-candidates", "ossdd-final", "unit-tests", "integrity", "setup", "enhancements", "split-data", "geometry",
            "angular", "vqa", "vqa-unsplit", *ENHANCEMENT_CHECKS, "full")
LOCAL_ONLY = frozenset({"dataset-pipeline", "sentinel1-acquisition", "ossdd", "ossdd-vtor", "ossdd-association", "ossdd-geometry", "ossdd-metadata", "ossdd-review", "ossdd-candidates", "ossdd-final", "vtor-vessel", *VTOR_PROFILES})
PROFILE_ALIASES = {"unit": "unit-tests", "benchmark": "split-data", "split": "split-data", "experimental-split": "split-data"}
FIXED = {p:(p,) for p in PROFILES}
FIXED["unit-tests"]=()
FIXED["full"]=("setup","enhancements","vqa-unsplit","split-data","vqa")
# Composite workflows follow the pipeline dependency order. VQA before split
# is unsplit; VQA after split is split-derived. A standalone vqa retains its
# explicitly documented split-derived meaning.
ORDER=("setup","enhancements","vqa-unsplit","split-data","vqa")

def canonical_profile(value):
    if not isinstance(value,str) or len(value)>100:
        raise ValueError("Unknown validation profile")
    value=value.lower()
    value=PROFILE_ALIASES.get(value,value)
    if value in FIXED:
        return value
    tokens=value.replace("experimental-split","split").replace("split-data","split").split("-")
    if len(tokens)<2 or any(t not in {"setup","enhancements","split","vqa"} for t in tokens):
        raise ValueError("Unknown validation profile")
    operations=[]
    split_seen=False
    for token in tokens:
        if token=="split":
            split_seen=True
            operations.append("split-data")
        elif token=="vqa":
            operations.append("vqa" if split_seen else "vqa-unsplit")
        else:
            operations.append(token)
    indices=[ORDER.index(op) for op in operations]
    if indices!=sorted(set(indices)):
        raise ValueError("Workflow must follow setup → enhancements → unsplit VQA → split → split VQA; no repeated operations")
    return "-".join(tokens)

def operations(profile):
    profile=canonical_profile(profile)
    if profile in FIXED:
        return FIXED[profile]
    split_seen=False
    result=[]
    for token in profile.split("-"):
        if token=="split":
            split_seen=True; result.append("split-data")
        elif token=="vqa":
            result.append("vqa" if split_seen else "vqa-unsplit")
        else:
            result.append(token)
    return tuple(result)

def public_profile_valid(value):
    """Only canonical names or explicitly recognized historical aliases."""
    try:
        return value in {"unit","benchmark"} or (canonical_profile(value)==value and value not in LOCAL_ONLY)
    except (ValueError,TypeError):
        return False
