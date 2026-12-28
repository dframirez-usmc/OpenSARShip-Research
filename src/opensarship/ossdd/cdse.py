"""Explicit metadata-only exact-name CDSE OData queries.

Public catalogue, no authentication, no SAFE retrieval. Do not resolve a
four-hex suffix, select nearest products, follow response URLs or persist tokens.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import time
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from ..products import SENTINEL1_PATTERN
from ..split_exports import require

ENDPOINT = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
MAX_BYTES = 2*1024*1024
ATTRIBUTES = frozenset({
    "orbitDirection","orbitNumber","relativeOrbitNumber","platformSerialIdentifier",
    "operationalMode","instrumentMode","productType","polarisationChannels",
    "beginningDateTime","endingDateTime","processingDate","processorVersion",
    "processingBaseline","instrumentConfigurationID","sliceNumber","totalSlices",
    "swathIdentifier","startTimeFromAscendingNode","completionTimeFromAscendingNode",
    "missionDataTakeId",
})


def query(scene_id):
    require(SENTINEL1_PATTERN.fullmatch(scene_id) is not None, "Expected full Sentinel-1 product name")
    return ENDPOINT+"?"+urlencode({"$filter":f"Collection/Name eq 'SENTINEL-1' and Name eq '{scene_id}.SAFE'",
                                  "$expand":"Attributes","$top":"100"})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def fetch(url):
    request=Request(url,headers={"Accept":"application/json","User-Agent":"OpenSARShip-Research/0.21.7"})
    with build_opener(NoRedirect()).open(request,timeout=20) as response:
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError("catalogue_response_too_large")
    return raw


def scalar(value):
    return value if type(value) in (str,int,float,bool) and (
        not isinstance(value,str) or len(value)<=1024) and (type(value) is not float or math.isfinite(value)) else None


def normalize(scene_id, raw):
    """Preserve exact-name rows only, retaining ambiguity and pagination."""
    obj=json.loads(raw,parse_constant=lambda _: None)
    if not isinstance(obj,dict) or not isinstance(obj.get("value"),list):
        raise ValueError("invalid_catalogue_response")
    rows=[]
    for item in obj["value"]:
        if not isinstance(item,dict):
            raise ValueError("invalid_catalogue_product")
        if item.get("Name")!=scene_id+".SAFE":
            continue
        attrs=item.get("Attributes") or []
        if not isinstance(attrs,list):
            raise ValueError("invalid_catalogue_attributes")
        date=item.get("ContentDate") or {}
        if not isinstance(date,dict):
            raise ValueError("invalid_catalogue_content_date")
        # Restrict persisted metadata to documented fields; no asset URLs.
        rows.append(dict(id=scalar(item.get("Id")),name=item["Name"],
                         content_start=scalar(date.get("Start")),content_end=scalar(date.get("End")),
                         content_length=scalar(item.get("ContentLength")),online=scalar(item.get("Online")),
                         publication_date=scalar(item.get("PublicationDate")),
                         attributes=sorted([dict(name=a["Name"],value=scalar(a.get("Value")),
                             value_type=scalar(a.get("ValueType"))) for a in attrs
                             if isinstance(a,dict) and a.get("Name") in ATTRIBUTES],
                             key=lambda a:(a["name"],repr(a["value"]),repr(a["value_type"])))))
    rows.sort(key=lambda r:(str(r["id"]),json.dumps(r,sort_keys=True)))
    if obj.get("@odata.nextLink"):
        status="incomplete_paginated_response"
    elif len(rows)==1 and isinstance(rows[0]["id"],str) and rows[0]["id"]:
        status="exact_name_unique"
    elif len(rows)>1:
        status="multiple_exact_names"
    elif rows:
        status="invalid_exact_name_record"
    elif obj["value"]:
        status="nonexact_response"
    else:
        status="no_exact_name"
    return dict(status=status,returned_rows=len(obj["value"]),matches=rows,
                response_sha256=hashlib.sha256(raw).hexdigest())


def lookup(scene_id, fetcher=None, sleep=time.sleep):
    fetcher=fetch if fetcher is None else fetcher
    url=query(scene_id)
    # A bounded retry for transient server/network errors. Record status without
    # exception text (which can contain transport diagnostics or credentials).
    for attempt in range(2):
        try:
            result=normalize(scene_id,fetcher(url))
            break
        except HTTPError as exc:
            result=dict(status="http_"+str(exc.code),returned_rows=0,matches=[],response_sha256=None)
            if exc.code not in (429,500,502,503,504):
                break
        except (URLError,TimeoutError,OSError):
            result=dict(status="network_unavailable",returned_rows=0,matches=[],response_sha256=None)
        except (ValueError,TypeError,OverflowError):
            result=dict(status="invalid_catalogue_response",returned_rows=0,matches=[],response_sha256=None)
            break
        if attempt==0:
            sleep(2)
    return dict(scene_id=scene_id,query=url,lookup_utc=datetime.now(timezone.utc).isoformat(),**result)
