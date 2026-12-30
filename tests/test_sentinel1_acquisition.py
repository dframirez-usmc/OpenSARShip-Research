"""Offline synthetic tests; never contact CDSE or download actual scenes."""
from contextlib import contextmanager
import csv
from dataclasses import asdict
import hashlib
import io
import json
from pathlib import Path
import stat
import sys
import zipfile

import pytest
import requests

from opensarship import acquisition as acq
from opensarship.sentinel1 import access, acquisition as s1, cdse, planning, safe
from opensarship.split_exports import digest, write_json, read_json


def make_plan(root, *, change=None):
    rows = []
    for i, (name, uid) in enumerate(planning.PILOT):
        rows.append(dict(scene_id=name, platform="S1A", product_code="GRDH", expected_polarizations='["VV", "VH"]',
                         candidate_patches=(392,217,167)[i], catalogue_status="exact_name_unique",
                         catalogue_identity_status="name_time_and_available_identity_fields_consistent",
                         cdse_uuid=uid,snapshot_content_bytes=10000,snapshot_online="True",
                         plan_status="exact_catalogue_product_planned"))
    if change:
        change(rows)
    identity = dict(schema=planning.PARENT_SCHEMA, fixture=True)
    dest = root/"reports"/"ossdd_final"/digest(identity)
    dest.mkdir(parents=True)
    path = dest/"scene_plan.csv"
    with path.open("w",newline="",encoding="utf-8") as fp:
        writer=csv.DictWriter(fp,fieldnames=planning.FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    write_json(dest/"manifest.json",dict(schema=planning.PARENT_SCHEMA,identity=identity,
               identity_sha256=dest.name,files={path.name:acq.hash_file(path)}))
    return path


@pytest.fixture
def plan(tmp_path):
    return make_plan(tmp_path)


@pytest.fixture
def product(plan,tmp_path):
    return planning.parse_plan(tmp_path,plan)[1][0]


def catalogue(product, **updates):
    match = planning.SENTINEL1_PATTERN.fullmatch(product.scene_id)
    def iso(key):
        return planning.stamp(match[key]).isoformat()
    row = dict(Id=product.uuid,Name=product.safe_name,ContentLength=10000,Online=True,
               ContentDate={"Start":iso("start_time"),"End":iso("stop_time")},
               Attributes=[{"Name":"orbitNumber","Value":int(match["absolute_orbit"]),"ValueType":"Integer"},
                           {"Name":"productType","Value":"IW_GRDH_1S","ValueType":"String"},
                           {"Name":"polarisationChannels","Value":"VV&VH","ValueType":"String"}],
               Checksum=[{"Algorithm":"MD5","Value":"0"*32}])
    row.update(updates)
    return json.dumps({"value":[row]}).encode()


def safe_bytes(product, *, wrong_polarization=False, wrong_checksum=False, extra=None, omit=None,
               unsafe_xml=False, wrong_time=False, wrong_orbit=False):
    match = planning.SENTINEL1_PATTERN.fullmatch(product.scene_id)
    def iso(key):
        return planning.stamp(match[key]).isoformat()
    assets = {}
    for pol in ("vv","vh"):
        stem = "s1a-iw-grd-"+pol+"-example"
        for name in (f"measurement/{stem}.tiff",f"annotation/{stem}.xml",
                     f"annotation/calibration/calibration-{stem}.xml",f"annotation/calibration/noise-{stem}.xml"):
            assets[name] = name.encode()
    if omit:
        assets.pop(next(k for k in assets if omit in k))
    refs = ""
    for i,(name,data) in enumerate(assets.items()):
        checksum = "0"*32 if wrong_checksum and i==0 else hashlib.md5(data,usedforsecurity=False).hexdigest()
        refs += f'<dataObject ID="a{i}"><byteStream size="{len(data)}"><fileLocation href="./{name}"/><checksum checksumName="MD5">{checksum}</checksum></byteStream></dataObject>'
    xml = f"""<xfdu:XFDU xmlns:xfdu="urn:ccsds:xfdu" xmlns:safe="urn:safe" xmlns:s1="urn:s1">
    <metadataSection><safe:platform><safe:familyName>SENTINEL-1</safe:familyName><safe:number>A</safe:number><safe:instrument><safe:familyName>SAR</safe:familyName><s1:mode>IW</s1:mode></safe:instrument></safe:platform>
    <safe:acquisitionPeriod><safe:startTime>{'2000-01-01T00:00:00Z' if wrong_time else iso('start_time')}</safe:startTime><safe:stopTime>{iso('stop_time')}</safe:stopTime></safe:acquisitionPeriod>
    <safe:orbitNumber type="start">{1 if wrong_orbit else int(match['absolute_orbit'])}</safe:orbitNumber>
    <s1:productType>GRD</s1:productType><s1:missionDataTakeID>{int(match['data_take_id'],16)}</s1:missionDataTakeID>
    <s1:transmitterReceiverPolarisation>VV</s1:transmitterReceiverPolarisation><s1:transmitterReceiverPolarisation>{'HH' if wrong_polarization else 'VH'}</s1:transmitterReceiverPolarisation>
    </metadataSection><dataObjectSection>{refs}</dataObjectSection></xfdu:XFDU>"""
    if unsafe_xml:
        xml = '<!DOCTYPE XFDU [<!ENTITY test "x">]>' + xml
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",compression=zipfile.ZIP_DEFLATED) as zf:
        for name,data in assets.items():
            zf.writestr(product.safe_name+"/"+name,data)
        zf.writestr(product.safe_name+"/manifest.safe",xml)
        if extra:
            zf.writestr(*extra)
    return buf.getvalue()


class Response:
    def __init__(self, data, status=200, headers=None, truncate=False):
        self.status_code = status
        self.headers = {"Content-Length":str(len(data)), "ETag":'"same-object"'} if headers is None else headers
        self.raw = io.BytesIO(data)


class Token:
    def __init__(self):
        self.calls=[]
    def get(self, force=False):
        self.calls.append(force)
        return "synthetic-secret"


def opener(responses, calls):
    @contextmanager
    def open_response(p, token, headers):
        assert token == "synthetic-secret"
        calls.append(headers)
        yield responses.pop(0)
    return open_response


def no_network(*args,**kwargs):
    pytest.fail("Unexpected network or credential operation")


def test_preview_manifest_bound_and_order(tmp_path,plan):
    report=planning.preview(tmp_path,plan,"pilot")
    assert [p["uuid"] for p in report["products"]] == [x[1] for x in planning.PILOT]
    assert report["selected_candidate_links"] == 776
    assert report["selected_products"] == 3
    assert report["network"] is False and not (tmp_path/"downloads").exists()


def test_plan_tamper(tmp_path,plan):
    plan.write_text("edited")
    with pytest.raises(ValueError,match="hash mismatch"):
        planning.parse_plan(tmp_path,plan)


def test_detached_plan_refused(tmp_path,plan):
    detached=tmp_path/"scene_plan.csv"; detached.write_bytes(plan.read_bytes())
    with pytest.raises(ValueError,match="exact reports"):
        planning.parse_plan(tmp_path,detached)


@pytest.mark.parametrize("mutation",[
    lambda rows: rows[0].update(cdse_uuid=rows[1]["cdse_uuid"]),
    lambda rows: rows[0].update(cdse_uuid="11111111-1111-1111-1111-111111111111"),
    lambda rows: rows[0].update(snapshot_online="False"),
    lambda rows: rows[0].update(scene_id="215C"),
    lambda rows: rows[0].update(expected_polarizations='["HH","HV"]'),
    lambda rows: rows[0].update(snapshot_content_bytes="-1"),
])
def test_plan_bad_identity(tmp_path,mutation):
    p=make_plan(tmp_path,change=mutation)
    with pytest.raises(ValueError):
        planning.parse_plan(tmp_path,p)


@pytest.mark.parametrize("updates",[
    {"Id":"00000000-0000-0000-0000-000000000000"},{"Online":False},
    {"ContentLength":None},{"ContentDate":{"Start":"2000-01-01","End":"2000-01-01"}},
    {"Attributes":[{"Name":"orbitNumber","Value":1}]},
    {"Attributes":[{"Name":"polarisationChannels","Value":"HH&HV"}]},
])
def test_catalogue_revalidation_blocks(product,updates):
    assert cdse.normalize(product,catalogue(product,**updates))["status"]=="blocked"


def test_catalogue_match(product):
    r=cdse.normalize(product,catalogue(product))
    assert r["status"]=="eligible" and r["record"]["id"]==product.uuid
    assert r["record"]["provider_checksums"][0]["scope"]=="catalogue_representation_unspecified"
    raw=json.loads(catalogue(product));raw["@odata.nextLink"]="never-follow"
    assert cdse.normalize(product,json.dumps(raw).encode())["status"]=="incomplete_paginated_response"


@pytest.mark.parametrize("url,expected",[
    ("https://download.dataspace.copernicus.eu/odata/v1/Products(x)/$value",True),
    ("https://zipper.dataspace.copernicus.eu/data",True),
    ("https://zipper.dataspace.copernicus.eu.evil.test/",False),
    ("http://download.dataspace.copernicus.eu/",False),
    ("https://user:secret@download.dataspace.copernicus.eu/",False),
    ("https://download.dataspace.copernicus.eu:444/",False),
    ("https://download.dataspace.copernicus.eu:invalid/",False),
])
def test_redirect_allowlist(url,expected):
    assert cdse.allowed_url(url) is expected


def test_tokens_refresh(monkeypatch):
    for k in ("CDSE_ACCESS_TOKEN","CDSE_REFRESH_TOKEN","CDSE_USERNAME","CDSE_PASSWORD","CDSE_TOTP"):
        monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("CDSE_USERNAME","user")
    monkeypatch.setenv("CDSE_PASSWORD","pw")
    calls=[]
    def request(data):
        calls.append(data.copy())
        return dict(access_token="access"+str(len(calls)),refresh_token="refresh",expires_in=100)
    ts=cdse.Tokens(request=request,clock=lambda:0)
    assert ts.get()=="access1" and ts.get()=="access1"
    assert ts.get(force=True)=="access2"
    assert calls[1]==dict(client_id="cdse-public",grant_type="refresh_token",refresh_token="refresh")
    assert "access" not in repr(ts)


def test_transfer_resume(tmp_path,product):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    calls=[]
    raw=b"abcdefgh"
    responses=[Response(raw[:3],headers={"Content-Length":"8","ETag":'"same-object"'}),
               Response(raw[3:],status=206,headers={"Content-Length":"5","Content-Range":"bytes 3-7/8","ETag":'"same-object"'})]
    budget=s1.Budget(20)
    result=s1.transfer(part,state,product,Token(),budget,opener=opener(responses,calls),sleep=lambda _:None)
    assert result["complete"] and part.read_bytes()==raw and budget.used==8
    assert calls==[{},{"Range":"bytes=3-"}]


@pytest.mark.parametrize("second",[
    Response(b"abcdefgh",status=200),
    Response(b"defgh",status=206,headers={"Content-Length":"5","Content-Range":"bytes 3-7/8","ETag":'"different"'}),
    Response(b"cdefgh",status=206,headers={"Content-Length":"6","Content-Range":"bytes 2-7/8","ETag":'"same-object"'}),
])
def test_transfer_rejects_unsafe_resume(tmp_path,product,second):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    calls=[]
    with pytest.raises(s1.RestartRequired):
        s1.transfer(part,state,product,Token(),s1.Budget(20),
                    opener=opener([Response(b"abc",headers={"Content-Length":"8","ETag":'"same-object"'}),second],calls),sleep=lambda _:None)
    assert part.read_bytes()==b"abc" and not read_json(state)["complete"]


def test_standalone_partial_without_strong_validator(tmp_path,product):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    with pytest.raises(s1.RestartRequired):
        s1.transfer(part,state,product,Token(),s1.Budget(20),
                    opener=opener([Response(b"abc",headers={"Content-Length":"8"})],[]),sleep=lambda _:None)
    assert part.read_bytes()==b"abc"


def test_transfer_budget_before_stream(tmp_path,product):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    with pytest.raises(ValueError,match="budget"):
        s1.transfer(part,state,product,Token(),s1.Budget(2),opener=opener([Response(b"abcd")],[]))
    assert not part.exists()


def test_transfer_unknown_length_budget(tmp_path,product):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    with pytest.raises(ValueError,match="budget"):
        s1.transfer(part,state,product,Token(),s1.Budget(2),opener=opener([Response(b"abcd",headers={})],[]))
    assert part.read_bytes()==b"ab"


def test_transfer_refresh_once(tmp_path,product):
    token=Token()
    s1.transfer(tmp_path/"archive.part",tmp_path/"transfer.json",product,token,s1.Budget(20),
                opener=opener([Response(b"",status=401),Response(b"abc")],[]),sleep=lambda _:None)
    assert token.calls==[False,True]


def test_tampered_partial_refused(tmp_path,product):
    part,state=tmp_path/"archive.part",tmp_path/"transfer.json"
    s1.transfer(part,state,product,Token(),s1.Budget(20),opener=opener([Response(b"abc")],[]))
    part.write_bytes(b"xyz")
    with pytest.raises(s1.RestartRequired):
        s1.transfer(part,state,product,Token(),s1.Budget(20),opener=no_network)


@pytest.mark.parametrize("kwargs",[
    dict(wrong_polarization=True),dict(wrong_checksum=True),dict(wrong_time=True),dict(wrong_orbit=True),
    dict(unsafe_xml=True),dict(omit="noise-s1a-iw-grd-vv"),
    dict(extra=("../escape",b"x")),dict(extra=("different.SAFE/manifest.safe",b"x")),
])
def test_safe_bad_archive(tmp_path,product,kwargs):
    path=tmp_path/"sample.zip";path.write_bytes(safe_bytes(product,**kwargs))
    sha=acq.hash_file(path)
    with pytest.raises(ValueError):
        safe.extract(tmp_path,path,product,sha)
    assert not acq.filesystem_path(tmp_path/"enhancements/sentinel1/safe"/sha).exists()


def test_safe_case_collision(tmp_path,product):
    path=tmp_path/"sample.zip"
    path.write_bytes(safe_bytes(product,extra=(product.safe_name+"/MEASUREMENT/file",b"collision")))
    with pytest.raises(ValueError,match="collision"):
        safe.extract(tmp_path,path,product,acq.hash_file(path))


def test_safe_symlink_member(tmp_path,product):
    link=zipfile.ZipInfo(product.safe_name+"/link");link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
    path=tmp_path/"sample.zip";path.write_bytes(safe_bytes(product,extra=(link,b"target")))
    with pytest.raises(ValueError,match="special"):
        safe.extract(tmp_path,path,product,acq.hash_file(path))


def test_safe_full_acquire_and_offline(tmp_path,plan,product):
    raw=safe_bytes(product)
    # Snapshot size is an estimate, not required to equal the actual ZIP.
    lookup=lambda p:cdse.normalize(p,catalogue(p,ContentLength=10000))
    calls=[]
    result=s1.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=20000,
                  lookup=lookup,tokens=Token(),opener=opener([Response(raw)],calls),sleep=lambda _:None)
    assert result["metrics"]["verified_products"]==1
    assert result["metrics"]["verified_archive_bytes"]==len(raw)
    assert result["metrics"]["verified_registrations"]==0
    # Receipt paths are for display, not necessarily valid Win32 I/O paths.
    receipt=acq.filesystem_path(result["local"]["receipts"][0])
    r=read_json(receipt)
    assert r["provider_checksum_comparison"][0]["status"]=="different_representation_or_mismatch"
    assert "synthetic-secret" not in receipt.read_text()
    original=receipt.read_bytes()
    warm=s1.run(tmp_path,plan,mode="offline",lookup=no_network,opener=no_network)
    assert warm["digests"]==result["digests"] and warm["metrics"]["transferred_payload_bytes"]==0
    repeat=s1.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=20000,
                  lookup=no_network,opener=no_network)
    assert repeat["digests"]==result["digests"] and receipt.read_bytes()==original
    asset=acq.filesystem_path(warm["local"]["safe"][0])/product.safe_name/"measurement/s1a-iw-grd-vv-example.tiff"
    assert asset.is_file()  # Must corrupt an existing, verified asset, not create a new file.
    asset.write_bytes(b"altered")
    with pytest.raises(ValueError,match="file mismatch"):
        s1.run(tmp_path,plan,mode="offline",lookup=no_network,opener=no_network)


def test_acquire_requires_authorization(tmp_path,plan):
    with pytest.raises(ValueError,match="authorization"):
        s1.run(tmp_path,plan,mode="download",max_download_bytes=20000,lookup=no_network,opener=no_network)
    with pytest.raises(ValueError,match="download mode"):
        s1.run(tmp_path,plan,mode="offline",authorize_download=True,lookup=no_network,opener=no_network)
    assert not (tmp_path/"downloads").exists()


def test_catalogue_snapshot_no_download(tmp_path,plan):
    result=s1.run(tmp_path,plan,mode="catalogue",selection="pilot",lookup=lambda p:cdse.normalize(p,catalogue(p)),opener=no_network)
    assert result["metrics"]["eligible_products"]==3
    assert not (tmp_path/"downloads").exists()


def test_offline_missing_no_creation(tmp_path,plan):
    with pytest.raises(FileNotFoundError):
        s1.run(tmp_path,plan,mode="offline",lookup=no_network,opener=no_network)
    assert not (tmp_path/"downloads").exists()


def test_restart_preserves_previous_partial(tmp_path,plan,product):
    lookup=lambda p:cdse.normalize(p,catalogue(p))
    raw=safe_bytes(product)
    with pytest.raises(s1.RestartRequired):
        s1.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=20000,
               lookup=lookup,tokens=Token(),opener=opener([Response(raw[:10],headers={"Content-Length":str(len(raw))})],[]),sleep=lambda _:None)
    result=s1.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=20000,
                  lookup=lookup,tokens=Token(),restart_partial=True,opener=opener([Response(raw)],[]))
    assert result["metrics"]["verified_products"]==1
    # Preserve the extended namespace through glob and the subsequent read.
    abandoned=list(acq.filesystem_path(tmp_path/"downloads/sentinel1/grd").glob(".abandoned-*"))
    assert len(abandoned)==1 and (abandoned[0]/(product.archive_name+".part")).read_bytes()==raw[:10]


def test_validation_profile(tmp_path,plan,monkeypatch):
    tools=Path(__file__).resolve().parents[1]/"tools"
    monkeypatch.syspath_prepend(str(tools))
    import validate_release
    import validation_profiles
    assert "sentinel1-acquisition" in validation_profiles.LOCAL_ONLY
    assert not validation_profiles.public_profile_valid("sentinel1-acquisition")
    steps=validate_release.make_plan("sentinel1-acquisition",tmp_path,sentinel1_scene_plan=plan,sentinel1_selection="pilot")
    assert [s["name"] for s in steps]==["pip-check","pytest","compile","sentinel1-acquisition"]
    assert "--offline" in steps[-1]["argv"] and "--download" not in steps[-1]["argv"]
    with pytest.raises(ValueError):
        validate_release.make_plan("sentinel1-acquisition",tmp_path)
    with pytest.raises(ValueError):
        validate_release.make_plan("unit-tests",tmp_path,sentinel1_scene_plan=plan)


def test_supplied_access_token_not_verified(monkeypatch):
    monkeypatch.setenv("CDSE_ACCESS_TOKEN", "synthetic-token")
    monkeypatch.delenv("CDSE_REFRESH_TOKEN", raising=False)
    def forbidden(_):
        pytest.fail("Standalone supplied token must not trigger an implicit token request")
    tokens = cdse.Tokens(request=forbidden)
    assert tokens.get() == "synthetic-token"
    assert tokens.service_token_issued is False


# Metadata-only product access: independent of full ZIP acquisition.


def manifest_bytes(product, **kwargs):
    with zipfile.ZipFile(io.BytesIO(safe_bytes(product, **kwargs))) as zf:
        return zf.read(product.safe_name + "/manifest.safe")


def manifest_opener(responses, calls):
    @contextmanager
    def open_response(p, token):
        assert token == "synthetic-secret"
        calls.append(p.uuid)
        yield responses.pop(0)
    return open_response


def test_manifest_endpoint_exact_product(product):
    url = cdse.manifest_url(product)
    assert url == (f"{cdse.DOWNLOAD}({product.uuid})/Nodes({product.safe_name})/"
                   "Nodes(manifest.safe)/$value")
    assert url != cdse.download_url(product)
    assert cdse.allowed_url(url)


def test_probe_access_preserves_manifest_without_archive(tmp_path, plan, product):
    raw = manifest_bytes(product)
    calls = []
    result = access.run(tmp_path, plan, lookup=lambda p: cdse.normalize(p, catalogue(p)),
                        tokens=Token(), opener=manifest_opener([Response(raw)], calls))
    assert calls == [product.uuid]
    assert result["metrics"]["manifest_access_confirmed"] == 1
    assert result["metrics"]["metadata_payload_bytes"] == len(raw)
    assert result["metrics"]["archive_payload_bytes"] == 0
    assert result["metrics"]["verified_archive_products"] == 0
    assert result["metrics"]["verified_registrations"] == 0
    assert not (tmp_path / "downloads").exists()
    dest = acq.filesystem_path(result["local"]["access_probe"])
    row = result["records"][0]
    assert row["identity"]["absolute_orbit"] == 10568
    assert row["metadata_sha256"] == hashlib.sha256(raw).hexdigest()
    assert (dest / row["metadata_file"]).read_bytes() == raw
    assert "synthetic-secret" not in (dest / "records.json").read_text()
    from opensarship.split_exports import verify_manifest
    verify_manifest(dest, access.SCHEMA)


@pytest.mark.parametrize("status,expected", [(403,"forbidden"), (404,"manifest_endpoint_not_found"),
                                                (429,"rate_limited"), (503,"service_error")])
def test_probe_http_error_never_reads_body(product, status, expected):
    response = Response(b"provider secret", status=status)
    response.raw = type("ForbiddenRead", (), {"read": staticmethod(no_network)})()
    row, raw = access.probe_one(product, Token(), manifest_opener([response], []))
    assert row["status"] == expected and row["http_status"] == status
    assert row["metadata_payload_bytes"] == 0 and raw is None


def test_probe_401_refresh_only_once(product):
    tokens = Token()
    calls = []
    row, raw = access.probe_one(product, tokens, manifest_opener([
        Response(b"secret error", status=401), Response(manifest_bytes(product))], calls))
    assert tokens.calls == [False, True]
    assert len(calls) == 2 and row["status"] == "manifest_access_confirmed"
    assert raw == manifest_bytes(product)


def test_probe_repeated_401_stops(product):
    calls = []
    tokens = Token()
    row, raw = access.probe_one(product, tokens, manifest_opener([
        Response(b"secret", status=401), Response(b"secret", status=401)], calls))
    assert row["status"] == "unauthorized" and row["metadata_payload_bytes"] == 0
    assert tokens.calls == [False, True] and raw is None and len(calls) == 2


@pytest.mark.parametrize("headers,status", [
    ({"Content-Length": str(2*1024**2)}, "metadata_size_rejected"),
    ({"Content-Length": "1700000000"}, "metadata_size_rejected"),
    ({"Content-Length": "abc"}, "invalid_content_length"),
    ({"Content-Encoding": "gzip"}, "unsupported_content_encoding"),
])
def test_probe_rejects_invalid_or_giant_response_before_read(product, headers, status):
    response = Response(b"", headers=headers)
    response.raw = type("ForbiddenRead", (), {"read": staticmethod(no_network)})()
    row, raw = access.probe_one(product, Token(), manifest_opener([response], []))
    assert row["status"] == status and raw is None and row["metadata_payload_bytes"] == 0


def test_probe_chunked_hard_cap(product, monkeypatch):
    monkeypatch.setattr(access, "MAX_METADATA_BYTES", 100)
    monkeypatch.setattr(access, "CHUNK_BYTES", 32)
    stream = io.BytesIO(b"x"*1000)
    response = Response(b"", headers={})
    response.raw = stream
    row, raw = access.probe_one(product, Token(), manifest_opener([response], []))
    assert row["status"] == "metadata_byte_cap_reached"
    assert raw is None and stream.tell() == row["metadata_payload_bytes"] == 100


def test_probe_truncated_response(product):
    data = manifest_bytes(product)
    row, raw = access.probe_one(product, Token(), manifest_opener([
        Response(data[:10], headers={"Content-Length": str(len(data))})], []))
    assert row["status"] == "metadata_length_mismatch" and raw is None
    assert row["metadata_payload_bytes"] == 10


@pytest.mark.parametrize("raw", [b"<html>not a SAFE</html>", b"PK\x03\x04", b'<bad/>',
                                b'<!DOCTYPE XFDU [<!ENTITY a "x">]><XFDU>&a;</XFDU>'])
def test_probe_invalid_metadata_never_retained(product, raw):
    row, payload = access.probe_one(product, Token(), manifest_opener([Response(raw)], []))
    assert row["status"] == "invalid_safe_manifest" and payload is None
    assert row["metadata_sha256"] is None


def test_probe_identity_unverified_preserves_review_evidence(tmp_path, plan, product):
    data = manifest_bytes(product, wrong_time=True)
    result = access.run(tmp_path, plan, lookup=lambda p: cdse.normalize(p,catalogue(p)),
                        tokens=Token(), opener=manifest_opener([Response(data)], []))
    row = result["records"][0]
    assert row["status"] == "manifest_identity_unverified"
    assert result["metrics"]["valid_xfdu_manifests"] == 1
    assert result["metrics"]["manifest_access_confirmed"] == 0
    assert (acq.filesystem_path(result["local"]["access_probe"]) / row["metadata_file"]).read_bytes() == data
    assert not (tmp_path / "downloads").exists()


def test_probe_catalogue_blocked_no_credentials(tmp_path, plan):
    result=access.run(tmp_path, plan,
                      lookup=lambda p: cdse.normalize(p,catalogue(p,Online=False)),
                      tokens=type("NoToken", (), {"get": staticmethod(no_network)})(), opener=no_network)
    assert result["records"][0]["status"] == "catalogue_blocked"
    assert result["metrics"]["metadata_payload_bytes"] == 0
    assert not (tmp_path / "downloads").exists()


def test_probe_pilot_exact_roster(tmp_path, plan):
    products=planning.parse_plan(tmp_path,plan,"pilot")[1]
    calls=[]
    result=access.run(tmp_path,plan,selection="pilot",
                      lookup=lambda p:cdse.normalize(p,catalogue(p)),tokens=Token(),
                      opener=manifest_opener([Response(manifest_bytes(p)) for p in products],calls))
    assert calls == [p.uuid for p in products]
    assert result["metrics"]["manifest_access_confirmed"] == 3
    assert result["metrics"]["archive_payload_bytes"] == 0


def test_probe_transport_sanitizes_failure(product):
    @contextmanager
    def failing_opener(*args):
        raise cdse.ServiceError("synthetic private URL")
        yield  # pragma: no cover
    row, raw = access.probe_one(product, Token(), failing_opener)
    assert row["status"] == "transport_failed" and raw is None
    assert "private URL" not in json.dumps(row)


def test_manual_session_does_not_consume_redirect_body(monkeypatch):
    # Requests normally prepares Response.next by consuming the redirect body,
    # even when allow_redirects=False and stream=True.
    def respond(self, request, **kwargs):
        response = requests.Response()
        response.status_code = 302
        response.headers["Location"] = "https://zipper.dataspace.copernicus.eu/next"
        response.url = request.url
        response.request = request
        response.raw = type("UnreadBody", (), {"read": staticmethod(no_network),
            "stream": staticmethod(no_network), "close": lambda self: None})()
        return response
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", respond)
    with cdse.manual_session() as session:
        with session.get("https://download.dataspace.copernicus.eu/example",
                         stream=True, allow_redirects=False) as response:
            assert response.status_code == 302
            assert response.next is None


@pytest.mark.parametrize("flag", ["--download", "--authorize-download","--restart-partial"])
def test_probe_cli_rejects_large_transfer_options(flag, monkeypatch):
    import importlib.util
    script = Path(__file__).resolve().parents[1] / "scripts" / "acquire_sentinel1.py"
    spec = importlib.util.spec_from_file_location("test_acquire_sentinel1_cli",script)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(access, "run", no_network)
    monkeypatch.setattr(s1, "run", no_network)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--scene-plan","unused.csv","--probe-access",flag])
    assert exc.value.code == 2


def test_probe_redirect_outside_allowlist_never_followed(product, monkeypatch):
    calls = []
    def respond(self, request, **kwargs):
        calls.append(request.url)
        response = requests.Response()
        response.status_code = 302
        response.headers["Location"] = "https://untrusted.example/redirect"
        response.url = request.url
        response.request = request
        response.raw = type("UnreadBody", (), {"read": staticmethod(no_network),
            "stream": staticmethod(no_network), "close": lambda self: None})()
        return response
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", respond)
    row, raw = access.probe_one(product, Token())
    assert calls == [cdse.manifest_url(product)]
    assert row["status"] == "transport_failed" and raw is None
