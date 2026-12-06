import numpy as np
from scipy.optimize import milp
from opensarship.selection import build_selection_problem

def test_milp_exact_size_and_training_reservation():
    # Five groups. The last has a rare class that must remain in training.
    sizes=np.array([2,1,1,1,1]); allowed=np.array([True,True,True,True,False])
    a=np.array([2,1,0,0,0]); b=np.array([0,0,1,1,0]); rare=np.array([0,0,0,0,1])
    classes=[(a,2),(b,1),(rare,0)]
    coverage=[dict(task='mt_subtype',counts=v) for v in (a,b,rare)]
    strata=[('all',sizes,2)]
    p=build_selection_problem(sizes,allowed,classes,coverage,strata,np.array([2.,.9,.2,.8,1.]),2,42)
    result=milp(**p,options={'time_limit':5.,'mip_rel_gap':0.})
    assert result.success
    x=np.rint(result.x[:len(sizes)]).astype(int)
    assert sizes@x==2 and x[4]==0
    assert all(counts@x<=limit for counts,limit in classes)
    # Coverage beats the high-quality two-member single-class component.
    assert a@x==1 and b@x==1
    assert x[1]==1 and x[3]==1
