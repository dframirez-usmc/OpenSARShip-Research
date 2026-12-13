import numpy as np
import pytest
from opensarship.ground_plane import ground_spacing,square_transform,transform_points,transform_angle,resample,eligibility

def test_spacing():
    assert np.allclose(ground_spacing(3,14,30),[6,14])
    with pytest.raises(ValueError): ground_spacing(3,14,0)

def test_center_and_footprint():
    t,n=square_transform((20,40),[6,14],10,[30,4])
    assert np.allclose(transform_points(t,[30,4]),[(n-1)/2]*2)
    p=transform_points(t,[[-.5,-.5],[39.5,19.5]])
    assert np.all(p>=-.5-1e-10) and np.all(p<=n-.5+1e-10)
    assert np.allclose(transform_points(np.linalg.inv(t),p),[[-.5,-.5],[39.5,19.5]])

def test_angles():
    t,n=square_transform((20,40),[5,10],10)
    assert transform_angle(t,45)==pytest.approx(np.degrees(np.arctan(.5)))
    assert transform_angle(t,90)==pytest.approx(90)

def test_constant_and_mask():
    t,n=square_transform((8,16),[5,10],10,[2,3])
    a,m=resample(np.ones((8,16),dtype=complex)*3j,t,n)
    assert np.all(a[m]==3) and np.all(a[~m]==0)
    assert np.array_equal(a,resample(np.ones((8,16),dtype=complex)*3j,t,n)[0])
    assert m.any() and (~m).any()

def test_independent_flags():
    e=eligibility({"status":"control_residual","flag_angular_checks_passed":True})
    assert e["position"]=="failed" and e["direction"]=="conditional_pass" and not e["frame_verified"]
