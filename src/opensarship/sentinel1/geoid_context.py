"""Bounded, checksum-pinned EGM96 context; no implicit terrain or water truth."""
from pathlib import Path
import hashlib
import json
import math
import re
import tempfile

import numpy as np
import tifffile

from .. import acquisition as acq
from ..ossdd.acquisition import directory
from ..split_exports import digest, read_json, require, write_json
from ..ossdd import vtor as ov

FAMILY=("downloads","sentinel1","enrichment","geoid")
NAME="us_nga_egm96_15.tif"
CATALOG="https://cdn.proj.org/files.geojson"
URL="https://cdn.proj.org/"+NAME
SCHEMA="opensarship-sentinel1-egm96-grid-v1"
MAX_BYTES=32*1024**2


def catalogue_record(raw):
    data=json.loads(raw)
    require(data["type"]=="FeatureCollection","Unexpected PROJ grid catalogue")
    matches=[f["properties"] for f in data["features"] if f.get("properties",{}).get("name")==NAME]
    require(len(matches)==1,"Missing or ambiguous exact EGM96 grid")
    p=matches[0]
    sha=p.get("sha256sum")
    require(isinstance(sha,str) and re.fullmatch(r"[0-9a-fA-F]{64}",sha) is not None,"Missing provider grid SHA-256")
    size=p.get("file_size")
    require(size is None or type(size) is int and 0<size<=MAX_BYTES,"Grid catalogue size exceeds bound")
    require(p.get("url") in (None,URL),"Unexpected grid URL")
    return dict(name=NAME,url=URL,sha256=sha.lower(),size_bytes=size)


def fetch(url,limit):
    import requests
    with requests.get(url,stream=True,timeout=(20,90),allow_redirects=False) as r:
        require(r.status_code==200,"Failed exact PROJ CDN request")
        chunks=[];total=0
        for chunk in r.iter_content(1024*1024):
            total+=len(chunk)
            require(total<=limit,"PROJ payload exceeds configured byte cap")
            chunks.append(chunk)
        return b"".join(chunks)


class Grid:
    """Strict geographic, node-registered 15-minute global grid interpolation."""
    def __init__(self,path):
        with tifffile.TiffFile(path) as t:
            require(len(t.pages)==1,"Expected one geoid raster")
            page=t.pages[0]
            require(page.shape in ((721,1440),(721,1441)),"Unexpected EGM96 grid dimensions")
            geo=t.geotiff_metadata or {}
            require(int(geo.get("GTModelTypeGeoKey",0))==2 and int(geo.get("GTRasterTypeGeoKey",0))==2
                    and int(geo.get("GeographicTypeGeoKey",0))==4326,"Expected node-registered WGS84 geographic geoid grid")
            scale=page.tags["ModelPixelScaleTag"].value
            tie=page.tags["ModelTiepointTag"].value
            require(len(scale)==3 and len(tie)==6 and abs(scale[0]-.25)<1e-9 and abs(scale[1]-.25)<1e-9
                    and all(abs(v)<1e-9 for v in tie[:3]) and abs(tie[4]-90)<1e-9
                    and (abs(tie[3]+180)<1e-9 or abs(tie[3])<1e-9),"Unexpected EGM96 grid transform")
            self.west=float(tie[3])
            self.values=np.asarray(page.asarray(),dtype=np.float64)
        require(np.isfinite(self.values).all() and np.max(np.abs(self.values))<200,"Invalid geoid undulation values")
        if self.values.shape[1]==1441:
            require(np.max(np.abs(self.values[:,0]-self.values[:,-1]))<1e-3,"Geoid longitude seam differs")
        self.values=self.values[:,:1440]

    def sample(self,latitude,longitude):
        require(math.isfinite(latitude) and math.isfinite(longitude) and -90<=latitude<=90 and -180<=longitude<=180,"Invalid geoid coordinate")
        y=(90-latitude)*4
        i=min(719,int(math.floor(y)));dy=y-i
        x=((longitude-self.west)%360)*4
        j=int(math.floor(x))%1440;dx=x-math.floor(x);k=(j+1)%1440
        z=self.values
        return float((1-dy)*((1-dx)*z[i,j]+dx*z[i,k])+dy*((1-dx)*z[i+1,j]+dx*z[i+1,k]))


def verify(root,path):
    root=acq.filesystem_root(Path(root))
    path=ov.owned(root,path,FAMILY,direct=True)
    require({p.name for p in path.iterdir()}=={NAME,"files.geojson","receipt.json"},"Unexpected geoid receipt contents")
    for p in path.iterdir():acq.check_plain(p)
    r=read_json(path/"receipt.json")
    require(r["schema"]==SCHEMA and r["receipt_sha256"]==digest({k:v for k,v in r.items() if k!="receipt_sha256"}),"Geoid receipt differs")
    require(0<(path/"files.geojson").stat().st_size<=MAX_BYTES,"Geoid catalogue size outside bound")
    raw=(path/"files.geojson").read_bytes()
    rec=catalogue_record(raw)
    require(rec==r["record"] and hashlib.sha256(raw).hexdigest()==r["catalogue_sha256"],"Geoid catalogue evidence differs")
    file=path/NAME
    require(0<file.stat().st_size<=MAX_BYTES and file.stat().st_size==r["payload_bytes"] and (rec["size_bytes"] is None or rec["size_bytes"]==r["payload_bytes"])
            and acq.hash_file(file)==rec["sha256"]==path.name,"Geoid grid checksum or size differs")
    return dict(path=path.relative_to(root).as_posix(),receipt_sha256=r["receipt_sha256"],grid_sha256=rec["sha256"]),Grid(file)


def acquire(root,fetcher=fetch):
    root=acq.filesystem_root(Path(root))
    raw=fetcher(CATALOG,MAX_BYTES);rec=catalogue_record(raw)
    dest=directory(root,*FAMILY,create=True)/rec["sha256"]
    if dest.exists():
        ref,_=verify(root,dest)
        return dest,dict(ref,downloaded_payload_bytes=0)
    payload=fetcher(URL,rec["size_bytes"] or MAX_BYTES)
    require(0<len(payload)<=MAX_BYTES and (rec["size_bytes"] is None or len(payload)==rec["size_bytes"])
            and hashlib.sha256(payload).hexdigest()==rec["sha256"],"Provider geoid payload checksum or size differs")
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".stage-") as tmp:
        stage=Path(tmp)/dest.name;stage.mkdir()
        (stage/NAME).write_bytes(payload);(stage/"files.geojson").write_bytes(raw)
        Grid(stage/NAME)
        receipt=dict(schema=SCHEMA,record=rec,catalogue_sha256=hashlib.sha256(raw).hexdigest(),payload_bytes=len(payload))
        write_json(stage/"receipt.json",dict(receipt,receipt_sha256=digest(receipt)))
        acq.publish_directory(stage,dest)
    ref,_=verify(root,dest)
    return dest,dict(ref,downloaded_payload_bytes=len(payload))
