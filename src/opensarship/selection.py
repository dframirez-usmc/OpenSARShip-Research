"""Original Phase 10 mixed-integer group selection objective and constraints."""
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

def build_selection_problem(sizes, allowed, class_constraints, coverage, strata, group_quality, N, seed):
    """Build original objective; quality uses signed legacy score/20 per group.

    Returns a dictionary compatible with scipy.optimize.milp. Group sizes,
    count vectors, and eligibility must use the same stable component order.
    """
    sizes=np.asarray(sizes,dtype=int); allowed=np.asarray(allowed,dtype=bool); ng=len(sizes)
    nc=len(coverage); ns=len(strata); nv=ng+nc+ns
    rr=[];cc=[];vv=[];lower=[];upper=[]
    def add(indices,values,lo=-np.inf,hi=np.inf):
        r=len(lower); ii=np.asarray(indices,dtype=int); a=np.asarray(values,dtype=float)
        rr.extend([r]*len(ii));cc.extend(ii.tolist());vv.extend(a.tolist());lower.append(lo);upper.append(hi)
    def add_counts(counts,lo=-np.inf,hi=np.inf,extra=None):
        ii=np.flatnonzero(counts); vals=counts[ii].astype(float)
        if extra is not None: ii=np.r_[ii,extra[0]];vals=np.r_[vals,extra[1]]
        add(ii,vals,lo,hi)
    add_counts(sizes,N,N)
    for counts,limit in class_constraints: add_counts(counts,hi=limit)
    for j,c in enumerate(coverage): add_counts(c['counts'],lo=0,extra=(ng+j,-1.))
    for j,(_,counts,target) in enumerate(strata):
        add_counts(counts,hi=target,extra=(ng+nc+j,-1.))
        add_counts(-counts,hi=-target,extra=(ng+nc+j,-1.))
    A=coo_matrix((vv,(rr,cc)),shape=(len(lower),nv)).tocsc()
    ub=np.r_[allowed.astype(float),np.ones(nc),np.full(ns,np.inf)]
    # Bound lower-priority contributions, so one additional primary subtype is more valuable than
    # every possible secondary-class improvement; quality cannot outweigh even one secondary class.
    quality=np.asarray(group_quality,dtype=float)
    rng=np.random.default_rng(seed); secondary_weight=10.*(N+1); primary_weight=secondary_weight*(nc+1)
    obj=np.r_[-quality+rng.random(ng)*1e-6,[-primary_weight if c['task']=='mt_subtype' else -secondary_weight for c in coverage],np.full(ns,0.03)]
    return dict(c=obj,integrality=np.r_[np.ones(ng+nc),np.zeros(ns)],
                bounds=Bounds(np.zeros(nv),ub),constraints=LinearConstraint(A,lower,upper))
