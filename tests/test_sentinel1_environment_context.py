"""Offline historical environmental plan and broadened OCN inventory tests."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from opensarship import acquisition as acq, runtime
from opensarship.sentinel1 import environment_context as e


def source(scene="a",scope="canonical",lon=10.,start="2015-04-04T23:58:00Z",stop="2015-04-04T23:59:00Z"):
    poly=dict(type="Polygon",coordinates=[[[lon,20],[lon+1,20],[lon+1,21],[lon,21],[lon,20]]])
    return dict(scene_id=scene,scope=scope,platform="S1A",mode="IW",orbit="123456",take="ABCDEF",
        start_utc=start,stop_utc=stop,footprint_json=json.dumps(poly))


def test_request_plan_complete_midnight_and_no_ais_substitution(tmp_path,monkeypatch):
    s=source()
    obs=[dict(observation_id="o",scene_id="a",sar_datetime_utc="2015-04-04T23:58:30Z"),
         dict(observation_id="p",scene_id="a",sar_datetime_utc="2015-04-05T03:00:00Z"),
         dict(observation_id="missing",scene_id="a",sar_datetime_utc=None)]
    pos=[dict(observation_id=k,position_id=k,kind="sar_center",frame="reported_geographic",status="available",latitude=20.1,longitude=10.1)
         for k in ("o","p")]
    pos.append(dict(pos[0],observation_id="missing",kind="ais_reported"))
    root=acq.filesystem_root(tmp_path)
    monkeypatch.setattr(e,"open_parents",lambda *args:(root,[s],obs,pos,dict(inventory={"path":"fixture","sha256":"hash"})))
    path,summary=e.plan(root,"fixture")
    assert summary["target_status"]=={"environment_request_candidate":2,"no_unique_reported_sar_center":1}
    assert summary["request_count"]==4 and summary["downloaded_bytes"]==0
    targets=e.sv.rows(path,"observation_targets");requests=e.sv.rows(path,"requests")
    assert {x["day"] for x in requests}=={"2015-04-04","2015-04-05"}
    assert next(t for t in targets if t["observation_id"]=="p")["time_basis"]=="catalogue_scene_midpoint"
    assert len(e.sv.rows(path,"request_targets"))==8
    assert all(r["west"]<10.1<r["east"] and r["estimated_field_bytes"]>0 for r in requests)
    assert e.plan(root,"fixture")[0]==path
    era=next(r for r in requests if r["provider"]=="era5")
    assert e.provider_request(era)["request"]["area"]==[era["north"],era["west"],era["south"],era["east"]]
    cur=next(r for r in requests if r["provider"]=="globcurrent")
    assert e.provider_request(cur)["variables"]==["uo","vo"] and e.provider_request(cur)["minimum_depth"]==0


def asset(s,gap_hours,*,lon=10.,platform="S1B"):
    x=e.inv.utc(s["stop_utc"])+timedelta(hours=gap_hours)
    q=source(lon=lon,start=e.inv.iso(x),stop=e.inv.iso(x+timedelta(seconds=30)))
    return dict(q,kind="OCN",platform=platform,status="catalogue_candidate",asset_id=str(gap_hours),catalogue_bytes=42)


def test_ocn_nested_temporal_windows_and_spatial_gate():
    s=source()
    clause=e.ocn_specs([s])[0]["clause"]
    assert "OData.CSC.Intersects" in clause and "contains(Name,'_OCN_')" in clause
    assert "S1A_" not in clause and "123456" not in clause and "ABCDEF" not in clause
    for gap,one,four in ((0,True,True),(1,True,True),(1.01,False,True),(4,False,True),(4.01,False,False)):
        r=e.ocn_link(s,asset(s,gap),True)
        assert (r["within_1h"],r["within_4h"])==(one,four) and not r["same_take"]
    assert not e.ocn_link(s,asset(s,.5,lon=50),True)["within_4h"]
    assert not e.ocn_link(s,asset(s,.5),False)["within_4h"]
    nofp=dict(s,footprint_json="null")
    assert "Intersects" not in e.ocn_specs([nofp])[0]["clause"]
    assert e.ocn_link(nofp,asset(s,.5),True)["status"]=="footprint_review"


def test_ocn_catalogue_replay_and_incomplete_scope(tmp_path,monkeypatch):
    s=source();root=acq.filesystem_root(tmp_path)
    parent,_=e.snapshots.publish(root,("fixture",),"fixture",{}, {}, {}, {})
    monkeypatch.setattr(e.discovery,"open_inventory",lambda *args:(parent,{},[s],[],[]))
    name="S1A_IW_OCN__2SDV_20150405T005900_20150405T005930_123456_ABCDEF_1234.SAFE"
    q=source()
    item=dict(Name=name,Id="00000000-0000-4000-8000-000000000001",ContentLength=100,Online=True,
              ContentDate=dict(Start="2015-04-05T00:59:00Z",End="2015-04-05T00:59:30Z"),
              GeoFootprint=json.loads(q["footprint_json"]))
    def fetch(url):return json.dumps(dict(value=[item])).encode()
    path,summary=e.discover_ocn(root,parent,lookup=True,fetcher=fetch)
    assert summary["candidate_sources_1h"]==summary["candidate_sources_4h"]==1
    assert summary["candidate_bytes"]==100 and summary["downloaded_bytes"]==0
    assert e.discover_ocn(root,parent,replay=path)[0]==path
    def malformed(url):return json.dumps(dict(value=[item,{"Name":"bad"}])).encode()
    _,bad=e.discover_ocn(root,parent,lookup=True,fetcher=malformed)
    assert bad["incomplete_queries"]==1 and bad["candidate_sources_4h"]==0


def test_delayed_bar_and_nested_progress(monkeypatch,capsys):
    monkeypatch.setattr(runtime,"_interactive_progress",lambda:True)
    bars=[]
    class Bar:
        def __init__(self,*args,**kw):self.kw=kw;self.count=0;self.items=args[0] if args else [];bars.append(self)
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def update(self,n):self.count+=n
        def __iter__(self):return iter(self.items)
    monkeypatch.setattr(runtime,"tqdm",Bar)
    @runtime.counted_operation
    def run():
        for i in runtime.progress(range(2),desc="quiet",quiet=True):
            assert list(runtime.progress(range(3)))==[0,1,2]
    run()
    assert bars[0].kw["delay"]==10 and bars[0].count==2
    assert all(b.kw["disable"] for b in bars[1:])
    assert capsys.readouterr().out==""
    monkeypatch.setattr(runtime,"_interactive_progress",lambda:False)
    @runtime.counted_operation
    def redirected():return list(runtime.progress(range(2),desc="lines",report_each=True,quiet=True))
    redirected()
    assert "COMPLETE | done 2/2" in capsys.readouterr().out


def test_pilot_plan_download_replay_and_semantics(tmp_path,monkeypatch):
    import numpy as np
    xr=pytest.importorskip("xarray")
    from opensarship.sentinel1 import environment_pilot as p
    s=source()
    obs=[dict(observation_id="o",scene_id="a",sar_datetime_utc="2015-04-04T23:58:30Z")]
    pos=[dict(observation_id="o",position_id="p",kind="sar_center",frame="reported_geographic",status="available",latitude=20.1,longitude=10.1)]
    root=acq.filesystem_root(tmp_path)
    monkeypatch.setattr(e,"open_parents",lambda *args:(root,[s],obs,pos,dict(inventory={"path":"fixture","sha256":"hash"})))
    plan,_=e.plan(root,"fixture")
    _,dry=p.run(root,plan,"era5")
    assert dry["downloaded_bytes"]==0
    _,tables=p.read_plan(root,plan)
    def fake(r,version,dest):
        times=np.array([r["stop_utc"].replace("Z","")],dtype="datetime64[s]")
        # Choose 23:00 for original day, 04:00 for following day (outside 4h).
        spacing=r["spacing_deg"]
        lats=np.array([20.,20.+spacing]);lons=np.array([10.,10.+spacing])
        names=("u10","v10") if r["provider"]=="era5" else ("uo","vo")
        coords=dict(time=times,latitude=lats,longitude=lons)
        dims=("time","latitude","longitude")
        arr=np.ones((1,2,2))
        if r["provider"]=="globcurrent":
            coords["depth"]=[0.];dims=("depth",)+dims;arr=arr[None]
        ds=xr.Dataset({names[0]:(dims,arr,{"units":"m s**-1"}),names[1]:(dims,arr*0,{"units":"m/s"})},coords=coords)
        ds.to_netcdf(str(dest),engine="scipy")
        return dict(client="fixture",preflight_bytes=dest.stat().st_size)
    for provider,version,direction in (("era5",None,270.),("globcurrent","202411",90.)):
        r=next(r for r in tables["requests"] if r["provider"]==provider and r["day"]=="2015-04-04")
        out,s=p.run(root,plan,provider,request_id=r["request_id"],version=version,acquire=True,downloader=fake)
        assert s["observations_within_1h"]==1 and s["downloaded_bytes"]>0
        rows=e.sv.rows(out,"samples")
        assert len(rows)==1 and rows[0]["direction_deg"]==direction and rows[0]["speed_m_s"]==1.
        replay,s=p.run(root,plan,provider,request_id=r["request_id"],version=version)
        assert out==replay and s["downloaded_bytes"]==0
    assert p.velocity(0,0,"era5")== (0.,None)
    assert p.velocity(0,1,"era5")== (1.,180.)


def test_provider_size_units():
    from opensarship.sentinel1.environment_pilot import marine_size_bytes
    assert marine_size_bytes(2.0)==2_000_000
    assert marine_size_bytes('0.49 MB')==490_000
    assert marine_size_bytes('2 KB')==2000
    assert marine_size_bytes('unknown') is None
    assert marine_size_bytes(float('nan')) is None


def test_environment_open_exact_canonical_component(tmp_path,monkeypatch):
    root=acq.filesystem_root(tmp_path)
    s=source()
    specs=dict(observations="observation_id:s scene_id:s sar_datetime_utc:s",
        position_evidence="position_id:s observation_id:s kind:s frame:s status:s latitude:f longitude:f")
    obs=[dict(observation_id="o",scene_id="a",sar_datetime_utc="2015-04-04T23:58:30Z")]
    pos=[dict(position_id="p",observation_id="o",kind="sar_center",frame="reported_geographic",status="available",latitude=20.1,longitude=10.1)]
    cp,_=e.snapshots.publish(root,("enhancements","vtor","canonical",e.vtor_canonical.VERSION),
        e.vtor_canonical.SCHEMA,{},specs,dict(observations=obs,position_evidence=pos),{})
    cr=e.ov.ref(root,cp)
    ip,_=e.snapshots.publish(root,("fixture",),"fixture",{}, {}, {}, {})
    review=dict(path="review",sha256="hash")
    graph=SimpleNamespace(ref=dict(path="graph",sha256="graph-hash"),manifest=dict(identity=dict(parents=dict(canonical=cr))))
    monkeypatch.setattr(e.discovery,"open_inventory",lambda *args:(ip,dict(identity=dict(parents=dict(review=review))),[s],[],[]))
    monkeypatch.setattr(e.inv,"open_inputs",lambda *args:(root,[s],dict(review=review),graph,None,None))
    path,summary=e.plan(root,ip)
    assert summary["observations"]==1 and e.sv.rows(path,"observation_targets")[0]["position_id"]=="p"
    graph.manifest["identity"]["parents"]["canonical"]=dict(cr,sha256="bad")
    with pytest.raises(ValueError,match="fingerprint"):
        e.plan(root,ip)
