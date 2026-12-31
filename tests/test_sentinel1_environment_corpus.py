"""Corpus replay, provenance, temporal support and aggregate byte safeguards."""
import math

import numpy as np
import pytest

from opensarship import acquisition as acq
from opensarship.sentinel1 import environment_context as e, environment_corpus as c, environment_pilot as p
from test_sentinel1_environment_context import source


def test_vector_interpolates_components_not_bearings():
    t=dict(observation_id="o",position_id="p",scene_id="s",latitude=20.,longitude=10.,
        sample_time_utc="2015-04-05T00:00:00Z",time_basis="reported_sar_within_sensing")
    def row(offset,lon,u,v,req):
        speed,direction=p.velocity(u,v,"globcurrent")
        return dict(observation_id="o",position_id="p",scene_id="s",provider="globcurrent",
            dataset=e.PROVIDERS["globcurrent"]["dataset"],dataset_version="202611",target_utc=t["sample_time_utc"],
            request_id=req,sample_utc=str(offset),delta_seconds=float(offset),within_1h=abs(offset)<=3600,
            grid_latitude=20.,grid_longitude=lon,eastward_m_s=u,northward_m_s=v,speed_m_s=speed,
            direction_deg=direction,direction_convention="current_toward_true_north",status="environment_vector_candidate")
    a,b=row(-1800,10.,-1.,2.,"a"),row(1800,10.,1.,2.,"b")
    result=c.vector(t,"globcurrent","202611",[a,b],["a","b"])
    assert result["status"]=="same_cell_temporal_interpolation"
    assert result["eastward_m_s"]==0. and result["northward_m_s"]==2. and result["direction_deg"]==0.
    assert result["nearest_request_id"]=="a" and result["max_vector_delta_4h_m_s"]==1.
    assert c.vector(t,"globcurrent","202611",[a,dict(b,grid_longitude=10.125)],["a","b"])["status"]=="nearest_within_1h"
    assert c.vector(t,"globcurrent","202611",[row(7200,10.,1.,2.,"a")],["a"])["speed_m_s"] is None
    assert c.vector(t,"globcurrent","202611",[row(7200,10.,1.,2.,"a")],["a"])["status"]=="only_within_4h_review"
    with pytest.raises(ValueError,match="Duplicate"):
        c.vector(t,"globcurrent","202611",[a,dict(a,request_id="b")],["a","b"])


def fixture(tmp_path,monkeypatch):
    xr=pytest.importorskip("xarray")
    s=source()
    obs=[dict(observation_id=k,scene_id="a",sar_datetime_utc="2015-04-04T23:58:30Z") for k in ("o","masked")]
    pos=[dict(observation_id=k,position_id=k,kind="sar_center",frame="reported_geographic",status="available",
              latitude=20.0,longitude=lon) for k,lon in (("o",10.0),("masked",10.24))]
    root=acq.filesystem_root(tmp_path)
    monkeypatch.setattr(e,"open_parents",lambda *args:(root,[s],obs,pos,dict(inventory={"path":"fixture","sha256":"hash"})))
    plan,_=e.plan(root,"fixture")
    calls=[]
    def fake(r,version,dest):
        calls.append(r["request_id"])
        lo=np.datetime64(r["start_utc"].replace("Z",""),"h")
        hi=np.datetime64(r["stop_utc"].replace("Z",""),"h")
        times=np.arange(lo,hi+np.timedelta64(1,"h"),np.timedelta64(1,"h")).astype("datetime64[s]")
        spacing=r["spacing_deg"]
        lats=[20.0];lons=np.arange(10.,10.25+spacing/2,spacing)
        cur=r["provider"]=="globcurrent"
        names=("uo","vo") if cur else ("u10","v10")
        coords=dict(time=times,latitude=lats,longitude=lons);dims=("time","latitude","longitude")
        # Force different component values either side of midnight.
        u=np.full((len(times),1,len(lons)),2. if r["day"]=="2015-04-04" else 4.)
        v=np.zeros_like(u)
        if cur:
            u[:,:,-1]=np.nan;v[:,:,-1]=np.nan
            coords["depth"]=[0.];dims=("depth",)+dims;u=u[None];v=v[None]
        ds=xr.Dataset({names[0]:(dims,u,{"units":"m s-1"}),names[1]:(dims,v,{"units":"m/s"})},coords=coords)
        ds.to_netcdf(str(dest),engine="scipy")
        return dict(client="fixture",preflight_bytes=dest.stat().st_size)
    return root,plan,calls,fake


def test_corpus_reuses_pilot_cross_midnight_and_offline(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    version="202611"
    out,s=c.run(root,plan,version=version)
    assert out is None and s["requests"]==4 and s["missing_requests"]==4 and not calls
    with pytest.raises(ValueError,match="Offline assembly"):
        c.run(root,plan,version=version,mode="assemble",downloader=fake)
    pilot,s=p.run(root,plan,"era5",acquire=True,downloader=fake)
    assert len(calls)==1
    result,s=c.run(root,plan,version=version,mode="download",downloader=fake)
    assert len(calls)==4 and s["reused_requests"]==1 and s["downloaded_requests"]==3
    assert s["providers"]["era5"]["primary"]==2 and s["providers"]["globcurrent"]["primary"]==1 and s["both_primary"]==1
    rows=e.sv.rows(result,"observation_vectors")
    vec=next(r for r in rows if r["provider"]=="globcurrent" and r["observation_id"]=="o")
    assert vec["status"]=="same_cell_temporal_interpolation" and vec["speed_m_s"]==pytest.approx(3.95)
    assert vec["lower_request_id"]!=vec["upper_request_id"] and vec["valid_samples_4h"]==8
    masked=next(r for r in rows if r["provider"]=="globcurrent" and r["observation_id"]=="masked")
    assert masked["status"]=="no_valid_vector" and masked["speed_m_s"] is None
    reqs=e.sv.rows(result,"requests")
    assert p.ov.ref(root,pilot)["path"] in {r["component_path"] for r in reqs}
    replay,s=c.run(root,plan,version=version,mode="assemble",downloader=fake)
    assert replay==result and s["downloaded_bytes"]==0 and len(calls)==4
    # Modified archived payload must fail even in preview.
    _,t=p.read_plan(root,plan);r=t["requests"][0]
    _,cache=p.request_cache(root,plan,r,p.provider_version(r["provider"],version))
    with (cache/"subset.nc").open("ab") as f:f.write(b"tamper")
    with pytest.raises(ValueError,match="receipt or payload"):
        c.run(root,plan,version=version)


def test_corpus_full_plan_cap_and_resume(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(c,"BUDGET",3*p.LIMIT)
    with pytest.raises(ValueError,match="full-plan cap"):
        c.run(root,plan,provider="era5",mode="download",downloader=fake)
    assert not calls
    monkeypatch.setattr(c,"BUDGET",100_000_000_000)
    def fail(r,v,dest):
        if calls:raise ValueError("fixture unavailable")
        return fake(r,v,dest)
    with pytest.raises(ValueError,match="completed subsets retained"):
        c.run(root,plan,version="202611",mode="download",downloader=fail)
    assert len(calls)==1
    _,s=c.run(root,plan,version="202611")
    assert s["cached_requests"]==1
    _,s=c.run(root,plan,version="202611",mode="download",downloader=fake)
    assert s["reused_requests"]==1 and len(calls)==4


def test_deferred_provider_retry_and_stable_replay(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    attempts=[]
    def refuse_once(r,v,dest):
        attempts.append(r["request_id"])
        if len(attempts)==1:raise p.ProviderRequestError("refused")
        return fake(r,v,dest)
    out,s=c.run(root,plan,version="202611",mode="download",downloader=refuse_once)
    assert len(attempts)==5 and attempts[0]==attempts[-1] and len(set(attempts[:4]))==4
    assert s["retried_requests"]==1 and s["downloaded_requests"]==4
    replay,s=c.run(root,plan,version="202611",mode="assemble",downloader=refuse_once)
    assert replay==out and s["retried_requests"]==0 and s["downloaded_bytes"]==0


def test_deferred_retry_exhaustion_retains_successes(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    attempts=[]
    def refuse(r,v,dest):
        attempts.append(r["request_id"])
        if r["request_id"]==attempts[0]:raise p.ProviderRequestError("refused")
        return fake(r,v,dest)
    with pytest.raises(ValueError,match="failed after deferred retry"):
        c.run(root,plan,version="202611",mode="download",downloader=refuse)
    assert len(attempts)==5 and attempts[-1]==attempts[0] and len(calls)==3
    _,s=c.run(root,plan,version="202611")
    assert s["cached_requests"]==3
    assert not list((root.joinpath(*c.FAMILY)).glob("*/manifest.json"))
    _,s=c.run(root,plan,version="202611",mode="download",downloader=fake)
    assert s["reused_requests"]==3 and s["downloaded_requests"]==1


def test_retry_budget_guard(tmp_path,monkeypatch):
    root,plan,calls,fake=fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(c,"BUDGET",7*p.LIMIT)
    with pytest.raises(ValueError,match="including deferred retries"):
        c.run(root,plan,version="202611",mode="download",downloader=fake)
    assert not calls
