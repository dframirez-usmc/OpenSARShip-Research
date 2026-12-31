"""Single-subset, byte-bounded historical wind/current pilot with offline replay."""
from collections import Counter
from datetime import datetime, timezone
import importlib.metadata
import json
import math
import re
from pathlib import Path
import shutil
import tempfile

import numpy as np

from .. import acquisition as acq
from ..ossdd import vtor as ov
from ..ossdd.acquisition import directory
from ..split_exports import digest, read_json, require, write_json
from . import bulk, environment_context as env, enrichment_inventory as inv, snapshots, spatial_vtor as sv

FAMILY=("enhancements","sentinel1","environment_pilot")
SCHEMA="opensarship-sentinel1-environment-pilot-v1"
POLICY="Nearest native cell (within half-grid spacing), UTC hourly samples within 4h; no extrapolation or wet-cell substitution; wind FROM and current TOWARD true north, no vessel labels."
LIMIT=100_000_000  # one explicit pilot, not an authorization for a corpus transfer
SPEC=("observation_id:s position_id:s scene_id:s request_id:s provider:s dataset:s dataset_version:s "
      "target_utc:s sample_utc:s delta_seconds:f within_1h:b grid_latitude:f grid_longitude:f "
      "eastward_m_s:f northward_m_s:f speed_m_s:f direction_deg:f direction_convention:s status:s")


def velocity(u,v,provider):
    require(provider in env.PROVIDERS,"Unknown vector convention")
    speed=math.hypot(u,v)
    toward=math.degrees(math.atan2(u,v))%360
    return speed,((toward+180)%360 if provider=="era5" else toward) if speed>0 else None


def read_plan(root,path):
    p=ov.owned(root,path,env.PLAN_FAMILY,direct=True);m=bulk._plain_manifest(p,env.PLAN_SCHEMA)
    require(m["identity"]["parents"]["policy"]==env.PLAN_POLICY,"Environmental plan policy differs")
    t={k:sv.rows(p,k) for k in env.PLAN_SPECS}
    require(all(len(v)==m["counts"][k] and digest(v)==m["identity"]["relations"][k] for k,v in t.items()),"Environmental plan relation differs")
    requests,links=env.request_rows(t["observation_targets"])
    require(requests==t["requests"] and links==t["request_targets"],"Environmental request replay differs")
    return p,t


def choice(t,provider,request_id=None):
    choices=[r for r in t["requests"] if r["provider"]==provider and (not request_id or r["request_id"]==request_id)]
    require(bool(choices),"No selected provider request")
    return min(choices,key=lambda r:(-r["target_count"],r["day"],r["west"],r["south"],r["request_id"]))


def marine_size_bytes(value):
    """Normalize official subset size fields (numeric MB or explicit SI units)."""
    if isinstance(value,(int,float)) and not isinstance(value,bool):
        size=value*1_000_000
    elif isinstance(value,str):
        m=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB)\s*",value,re.IGNORECASE)
        if not m:return None
        size=float(m[1])*{"B":1,"KB":1000,"MB":1_000_000,"GB":1_000_000_000,"TB":1_000_000_000_000}[m[2].upper()]
    else:return None
    return math.ceil(size) if math.isfinite(size) and size>0 else None


class ProviderRequestError(ValueError):
    """Sanitized provider-side failure; eligible for one deferred retry."""


def download(r,version,path):
    """Official clients only; preflight known result size or transfer estimate."""
    args=env.provider_request(r)
    try:
        if r["provider"]=="era5":
            import cdsapi
            result=cdsapi.Client(quiet=True,debug=False,progress=False).retrieve(args["dataset"],args["request"])
            size=getattr(result,"content_length",None)
            if callable(size):size=size()
            size=int(size) if size is not None else None
            require(size is not None and 0<size<=LIMIT,"CDS result size unknown or exceeds pilot cap")
            result.download(str(acq.ordinary_path(path)))
            require(path.stat().st_size==size,"CDS result size differs")
            return dict(client="cdsapi",client_version=importlib.metadata.version("cdsapi"),preflight_bytes=size)
        import copernicusmarine as cm
        require(version and version!="unversioned","Pin the actual GlobCurrent dataset version")
        args.update(dataset_version=version,coordinates_selection_method="inside",output_directory=acq.ordinary_path(path.parent),
            output_filename=path.name,disable_progress_bar=True,raise_if_updating=True)
        estimate=cm.subset(**args,dry_run=True)
        sizes=[marine_size_bytes(getattr(estimate,k,None)) for k in ("file_size","data_transfer_size")]
        require(all(x is not None and x<=LIMIT for x in sizes),
            "Marine subset size or transfer estimate unknown or exceeds pilot cap")
        cm.subset(**args)
        return dict(client="copernicusmarine",client_version=importlib.metadata.version("copernicusmarine"),
            preflight_bytes=max(sizes))
    except ImportError:raise ValueError("Install the official environmental provider client") from None
    except Exception as exc:
        # Avoid revealing provider URLs, account identifiers or API tokens.
        if isinstance(exc,ValueError) and str(exc) in ("CDS result size unknown or exceeds pilot cap","CDS result size differs",
            "Pin the actual GlobCurrent dataset version","Marine subset size or transfer estimate unknown or exceeds pilot cap"):
            raise
        raise ProviderRequestError("Environmental provider request failed ("+type(exc).__name__+"); check account, terms, dataset version and service availability") from None


def vector_samples(file,r,targets,version):
    """Native spatial cell and hourly samples; mask/units/depth checked."""
    try:import xarray as xr
    except ImportError:raise ValueError("Install xarray and netCDF4 for environmental sampling") from None
    provider=r["provider"];conv="wind_from_true_north" if provider=="era5" else "current_toward_true_north"
    names=("u10","v10") if provider=="era5" else ("uo","vo")
    out=[]
    with xr.open_dataset(file,decode_times=True,mask_and_scale=True) as ds:
        time="valid_time" if "valid_time" in ds.coords else "time"
        require(all(k in ds.coords for k in (time,"latitude","longitude")) and all(k in ds.data_vars for k in names),
            "Missing expected environmental variables or coordinates")
        if provider=="globcurrent":
            require("depth" in ds.coords and np.count_nonzero(ds.depth.values==0)==1,"No exact zero-depth current support")
            ds=ds.sel(depth=0.)
        u,v=(ds[k] for k in names)
        require(set(u.dims)==set(v.dims)=={time,"latitude","longitude"},"Unexpected environmental vector dimensions")
        for k in (u,v):
            units=str(k.attrs.get("units","")).replace(" ","").replace("**","").replace("^","")
            require(units in ("m/s","ms-1"),"Unexpected environmental velocity units")
        lats=np.asarray(ds.latitude.values,dtype=float);lons=np.asarray(ds.longitude.values,dtype=float)
        require(lats.ndim==lons.ndim==1 and len(lats)>0 and len(lons)>0 and np.isfinite(lats).all() and np.isfinite(lons).all(),
            "Invalid native environmental coordinates")
        spacing=r["spacing_deg"]
        for a in (lats,lons):
            require(len(a)==1 or np.allclose(np.abs(np.diff(a)),spacing,atol=1e-5,rtol=0),"Unexpected environmental grid spacing")
        require(len(set(lats))==len(lats) and len(set(lons))==len(lons),"Duplicate environmental grid coordinates")
        times=np.asarray(ds[time].values)
        require(np.issubdtype(times.dtype,np.datetime64) and times.ndim==1 and not np.isnat(times).any(),"Expected decoded Gregorian UTC time")
        epochs=times.astype("datetime64[s]").astype(np.int64)
        require(len(set(epochs))==len(epochs) and all(int(x)%3600==0 for x in epochs),"Expected unique hourly UTC samples")
        lo,hi=(inv.utc(r[k]).timestamp() for k in ("start_utc","stop_utc"))
        require(all(lo<=x<=hi for x in epochs),"Environmental file time outside request")
        # Validate native cells belong to requested box; handle 0..360 longitude
        # encodings, but do not copy seam cells or fill missing support.
        norm=(lons+180)%360-180
        mid=(r["west"]+r["east"])/2
        anchored=mid+(norm-mid+180)%360-180
        tol=1e-5
        require(np.all((lats>=r["south"]-tol)&(lats<=r["north"]+tol)) and np.all((anchored>=r["west"]-tol)&(anchored<=r["east"]+tol)),
            "Environmental file spatial extent outside request")
        uu=u.transpose(time,"latitude","longitude").values;vv=v.transpose(time,"latitude","longitude").values
        for t in targets:
            target=inv.utc(t["sample_time_utc"]).timestamp()
            dy=np.abs(lats-t["latitude"]);dx=np.abs((lons-t["longitude"]+180)%360-180)
            j,i=int(np.argmin(dy)),int(np.argmin(dx));valid=dy[j]<=spacing/2+tol and dx[i]<=spacing/2+tol
            base=dict(observation_id=t["observation_id"],position_id=t["position_id"],scene_id=t["scene_id"],
                request_id=r["request_id"],provider=provider,dataset=r["dataset"],dataset_version=version,
                target_utc=t["sample_time_utc"],direction_convention=conv)
            if not valid:
                out.append(dict(base,status="outside_native_cell_support"));continue
            indices=[k for k,x in enumerate(epochs) if abs(x-target)<=14400]
            if not indices:
                out.append(dict(base,status="no_hourly_sample_within_4h"));continue
            for k in indices:
                x,y=float(uu[k,j,i]),float(vv[k,j,i]);dt=float(epochs[k]-target)
                row=dict(base,sample_utc=inv.iso(datetime.fromtimestamp(int(epochs[k]),timezone.utc)),delta_seconds=dt,
                    within_1h=abs(dt)<=3600,grid_latitude=float(lats[j]),grid_longitude=float(norm[i]))
                if not (math.isfinite(x) and math.isfinite(y)):
                    out.append(dict(row,status="masked_or_missing_vector"));continue
                speed,direction=velocity(x,y,provider)
                out.append(dict(row,eastward_m_s=x,northward_m_s=y,speed_m_s=speed,direction_deg=direction,status="environment_vector_candidate"))
    return [{k:r.get(k) for k in (f.split(":")[0] for f in SPEC.split())} for r in out]


def provider_version(provider,version):
    require(provider in env.PROVIDERS,"Unknown provider")
    version="reanalysis_unversioned" if provider=="era5" else version
    require(isinstance(version,str) and 0<len(version)<=100 and all(c.isalnum() or c in "-_." for c in version),"Invalid dataset version")
    require(provider!="globcurrent" or version not in ("unversioned","reanalysis_unversioned"),"Pin the actual GlobCurrent dataset version")
    return version


def request_cache(root,p,r,version):
    parents=dict(plan=ov.ref(root,p),request=r,provider_version=version,policy=POLICY)
    family=directory(root,"downloads","sentinel1","enrichment","environment",create=True)
    return parents,family/digest(parents)


def verified_receipt(dest,parents):
    acq.check_plain(dest);file=dest/"subset.nc";rp=dest/"receipt.json"
    acq.check_plain(file);acq.check_plain(rp);receipt=read_json(rp)
    require(receipt["parents"]==parents and type(receipt["bytes"]) is int and 0<receipt["bytes"]<=LIMIT
        and file.stat().st_size==receipt["bytes"] and acq.hash_file(file)==receipt["sha256"],
        "Environmental pilot receipt or payload differs")
    n=receipt["transfer"]["preflight_bytes"]
    require(type(n) is int and 0<n<=LIMIT,"Environmental provider preflight size differs")
    return receipt


def run(root,plan_path,provider,*,request_id=None,version=None,acquire=False,downloader=download):
    root=acq.filesystem_root(Path(root));p,t=read_plan(root,plan_path);r=choice(t,provider,request_id)
    if provider=="globcurrent" and not version:
        require(not acquire,"Supply the actual dataset version from Copernicus Marine describe")
        return None,dict(request_id=r["request_id"],dataset=r["dataset"],target_observations=r["target_count"],version_required=True,downloaded_bytes=0)
    version=provider_version(provider,version)
    ids={j["observation_id"] for j in t["request_targets"] if j["request_id"]==r["request_id"]}
    targets=[j for j in t["observation_targets"] if j["observation_id"] in ids]
    return run_request(root,p,r,targets,version,acquire=acquire,downloader=downloader)


def run_request(root,p,r,targets,version,*,acquire=False,downloader=download):
    """Reuse the exact v1 pilot cache and snapshot, including earlier successful pilots."""
    provider=r["provider"];version=provider_version(provider,version)
    parents,dest=request_cache(root,p,r,version);family=dest.parent;key=dest.name
    require(len(targets)==r["target_count"] and len({j["observation_id"] for j in targets})==len(targets),"Environmental pilot target coverage differs")
    if not dest.exists() and not acquire:
        return None,dict(request_id=r["request_id"],dataset=r["dataset"],target_observations=r["target_count"],
            estimated_field_bytes=r["estimated_field_bytes"],pilot_cap_bytes=LIMIT,downloaded_bytes=0)
    if not dest.exists():
        require(r["estimated_field_bytes"]<=LIMIT and shutil.disk_usage(family).free>2*LIMIT,"Pilot exceeds planned field size or free-space reserve")
        with tempfile.TemporaryDirectory(prefix=".stage-",dir=family) as tmp:
            stage=Path(tmp)/key;stage.mkdir();file=stage/"subset.nc"
            transfer=downloader(r,version,file)
            require(type(transfer.get("preflight_bytes")) is int and 0<transfer["preflight_bytes"]<=LIMIT,"Environmental provider preflight size differs")
            require(file.is_file() and 0<file.stat().st_size<=LIMIT,"Invalid pilot payload size")
            receipt=dict(parents=parents,transfer=transfer,bytes=file.stat().st_size,sha256=acq.hash_file(file),retrieved_utc=cdse_now())
            write_json(stage/"receipt.json",receipt);acq.publish_directory(stage,dest)
        downloaded=receipt["bytes"]
    else:downloaded=0
    file=dest/"subset.nc";rp=dest/"receipt.json";receipt=verified_receipt(dest,parents)
    samples=vector_samples(file,r,targets,version)
    valid=[j for j in samples if j["status"]=="environment_vector_candidate"]
    summary=dict(provider=provider,target_observations=len(targets),rows=len(samples),valid_vectors=len(valid),
        observations_within_1h=len({j["observation_id"] for j in valid if j["within_1h"]}),
        observations_within_4h=len({j["observation_id"] for j in valid}),sample_status=dict(Counter(j["status"] for j in samples)),
        retained_bytes=receipt["bytes"],promoted_labels=0)
    out,_=snapshots.publish(root,FAMILY,SCHEMA,dict(parents,receipt_path=Path(acq.ordinary_path(rp)).relative_to(Path(acq.ordinary_path(root))).as_posix(),receipt_sha256=acq.hash_file(rp)),
        {"samples":SPEC},{"samples":samples},summary,csv_tables=("samples",))
    require(sv.rows(out,"samples")==samples,"Environmental sample readback differs")
    return out,dict(summary,downloaded_bytes=downloaded)


def cdse_now():
    return datetime.now(timezone.utc).isoformat()
