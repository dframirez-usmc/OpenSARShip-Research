"""Synthetic corpus-scale source acquisition: no live CDSE or large files."""
import hashlib
import io
import json
from pathlib import Path
import zipfile
from uuid import UUID

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opensarship import acquisition as acq, dataset_model, vtor_canonical
from opensarship.products import SENTINEL1_PATTERN
from opensarship.sentinel1 import bulk, cdse, safe, planning, acquisition
from opensarship.split_exports import digest, write_json, read_json
from test_sentinel1_acquisition import Response, Token, opener, no_network, safe_bytes

GRD=planning.PILOT[0][0]
SLC=GRD.replace("GRDH","SLC_").replace("215C","ABCD")
IDS={GRD:planning.PILOT[0][1],SLC:"12345678-aaaa-bbbb-cccc-000000000001"}


def product(name, size=10000):
    return planning.Product(name,IDS[name],0,size)


def raw_catalogue(name, **updates):
    p=product(name)
    match=SENTINEL1_PATTERN.fullmatch(name)
    row=dict(Id=p.uuid,Name=p.safe_name,Online=True,ContentLength=p.snapshot_bytes,
             ContentDate=dict(Start=planning.stamp(match["start_time"]).isoformat(),
                              End=planning.stamp(match["stop_time"]).isoformat()),
             Attributes=[{"Name":"productType","Value":f"{match['acquisition_mode']}_{match['product_code']}_1S"},
                         {"Name":"polarisationChannels","Value":"VV&VH"}])
    row.update(updates)
    return json.dumps({"value":[row]}).encode()


def lookup(name):
    return cdse.normalize_exact(name,raw_catalogue(name))


def revalidate(p):
    return cdse.normalize(p,raw_catalogue(p.scene_id))


def archive(p):
    if p.scene_id==GRD:
        return safe_bytes(p)
    # Reuse synthetic GRD manifest identity structure, with SLC-specific
    # measurement/annotation names for three sub-swaths in each polarization.
    original=io.BytesIO(safe_bytes(p))
    data={}
    with zipfile.ZipFile(original) as z:
        for f in z.namelist():
            rel=f.split("/",1)[1]
            if rel!="manifest.safe":
                for swath in ("iw1","iw2","iw3"):
                    name=rel.replace("iw-grd",swath+"-slc")
                    data[name]=name.encode()
        manifest=z.read(p.safe_name+"/manifest.safe").decode()
    manifest=manifest.replace("<s1:productType>GRD</s1:productType>","<s1:productType>SLC</s1:productType>")
    refs="".join(f'<dataObject ID="a{i}"><byteStream size="{len(b)}"><fileLocation href="./{n}"/><checksum checksumName="MD5">{hashlib.md5(b,usedforsecurity=False).hexdigest()}</checksum></byteStream></dataObject>'
                 for i,(n,b) in enumerate(data.items()))
    manifest=manifest.split("<dataObjectSection>")[0]+"<dataObjectSection>"+refs+"</dataObjectSection></xfdu:XFDU>"
    data["manifest.safe"]=manifest.encode()
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for n,b in data.items():
            z.writestr(p.safe_name+"/"+n,b)
    return out.getvalue()


@pytest.fixture
def model(tmp_path):
    root=acq.filesystem_root(tmp_path)
    ident=dict(schema=vtor_canonical.SCHEMA,fixture=True)
    d=root/"enhancements/vtor/canonical"/vtor_canonical.VERSION/digest(ident)
    d.mkdir(parents=True)
    rows={
        "source_products":[dict(scene_id=n,data_take_group_id="t",product_type="GRD" if n==GRD else "SLC") for n in (GRD,SLC)],
        "observations":[dict(observation_id="a",scene_id=GRD),dict(observation_id="b",scene_id=SLC),dict(observation_id="c",scene_id=GRD)],
        "source_records":[dict(observation_id="a",dataset="OpenSARShip-1"),dict(observation_id="b",dataset="OpenSARShip-2"),
                          dict(observation_id="c",dataset="OpenSARShip-2")],
        "source_files":[dict(dataset="OpenSARShip-1",relative_path=f"OpenSARShip_1/{GRD}/Metadata.xml"),
                        dict(dataset="OpenSARShip-2",relative_path=f"OpenSARShip_2/{SLC}/Metadata.xml")]}
    files={}
    for name, records in rows.items():
        p=d/(name+".parquet")
        pq.write_table(pa.Table.from_pylist(records),p)
        files[p.name]=acq.hash_file(p)
    write_json(d/"manifest.json",dict(schema=vtor_canonical.SCHEMA, identity=ident,identity_sha256=d.name,
                                    files=files,counts={n:len(r) for n,r in rows.items()}))
    return dataset_model.publish(root,d)


@pytest.fixture
def plan(tmp_path,model):
    dest, p=bulk.discover(tmp_path,model,lookup=lookup,workers=2)
    return dest


def test_canonical_roster_no_ossdd(tmp_path,model):
    parent,rows=bulk.roster(tmp_path,model)
    assert [r["scene_id"] for r in rows]==[GRD,SLC]
    assert rows[0]["datasets"]==["OpenSARShip-1","OpenSARShip-2"]
    assert rows[0]["canonical_observations"]==2
    assert rows[1]["product_type"]=="SLC"
    assert not (tmp_path/"downloads").exists()


def test_bulk_discovery_exact_uuid_and_estimates(tmp_path,plan):
    p=bulk.open_plan(tmp_path,plan)
    assert bulk.summary(p)["eligible_products"]==2
    assert bulk.summary(p)["catalogue_bytes"]==20000
    assert [r["record"]["id"] for r in p["records"]]==[IDS[GRD],IDS[SLC]]
    assert not (tmp_path/"downloads").exists()


def test_discovery_no_exact_match_does_not_substitute(tmp_path,model):
    def blocked(name):
        return lookup(name) if name==GRD else cdse.normalize_exact(name,b'{"value":[]}')
    dest,p=bulk.discover(tmp_path,model,lookup=blocked)
    assert bulk.summary(p)["blocked_products"]==1
    assert p["records"][1]["status"]=="no_exact_name"


def test_discovery_duplicate_uuid_blocks_both(tmp_path,model):
    def duplicate(name):
        return cdse.normalize_exact(name,raw_catalogue(name,Id=IDS[GRD]))
    _,p=bulk.discover(tmp_path,model,lookup=duplicate)
    assert bulk.summary(p)["eligible_products"]==0
    assert all("uuid_also_assigned_to_other_scene" in r["reasons"] for r in p["records"])


def test_plan_tampering_refused(tmp_path,plan):
    p=plan/"roster.json"
    p.write_bytes(p.read_bytes()+b" ")
    with pytest.raises(ValueError,match="hash mismatch"):
        bulk.open_plan(tmp_path,plan)


def test_archive_only_audit_slc_multiple_swaths(tmp_path):
    p=product(SLC)
    z=tmp_path/"slc.zip"
    z.write_bytes(archive(p))
    inv=safe.audit_archive(z,p,acq.hash_file(z))
    assert inv["safe_evidence"]["product_type"]=="SLC"
    assert len([r for r in inv["files"] if r["relative_path"].startswith("measurement/")])==6
    assert all("sha256" in r["hashes"] for r in inv["files"])
    assert not (tmp_path/"enhancements").exists()


def test_bulk_transfer_resume_receipt_and_offline(tmp_path,plan):
    calls=[]
    responses=[Response(archive(product(n))) for n in (GRD,SLC)]
    result=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
                    min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,opener=opener(responses,calls),sleep=lambda _:None)
    assert result["metrics"]["verified_this_run"]==2 and len(calls)==2
    assert not (tmp_path/"enhancements/sentinel1/safe").exists()
    warm=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
                  min_free_bytes=planning.RESERVE,lookup=no_network,opener=no_network)
    assert warm["metrics"]["cached_receipt_products"]==2
    assert warm["metrics"]["available_archive_receipts"]==2 and warm["metrics"]["remaining_selected_products"]==0
    assert warm["metrics"]["transferred_payload_bytes"]==0
    offline=bulk.run(tmp_path,plan,mode="offline",lookup=no_network,opener=no_network)
    assert offline["metrics"]["verified_this_run"]==2
    target=acq.filesystem_path(tmp_path/"downloads/sentinel1/bulk/grd"/IDS[GRD]/product(GRD).archive_name)
    data=target.read_bytes()
    target.write_bytes(bytes([data[0]^1])+data[1:])
    replay=bulk.run(tmp_path,plan,mode="offline",lookup=no_network,opener=no_network)
    assert replay["metrics"]["failed_products"]==1
    assert replay["metrics"]["verified_this_run"]==1


def test_bulk_budget_defers_without_auth(tmp_path,plan):
    result=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=1,
                    min_free_bytes=planning.RESERVE,tokens=type("NoToken",(),{"get":staticmethod(no_network)})(),
                    lookup=revalidate,opener=no_network)
    assert result["metrics"]["deferred_products"]==2
    assert result["metrics"]["transferred_payload_bytes"]==0


def test_bulk_continues_after_failed_product(tmp_path,plan):
    calls=[]
    responses=[Response(b"not a ZIP"),Response(archive(product(SLC)))]
    result=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
                    min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,opener=opener(responses,calls))
    assert [r["status"] for r in result["records"]]==["failed_preserved","verified_archive"]
    partial=acq.filesystem_path(tmp_path/"downloads/sentinel1/bulk/grd"/(".partial-"+IDS[GRD]))
    assert (partial/(product(GRD).archive_name+".part")).read_bytes()==b"not a ZIP"
    assert read_json(partial/"transfer.json")["complete"] is True
    assert result["metrics"]["failed_products"]==1


def test_bulk_no_transfer_without_authorization(tmp_path,plan):
    with pytest.raises(ValueError,match="authorization"):
        bulk.run(tmp_path,plan,mode="download",max_download_bytes=100000,lookup=no_network,opener=no_network)
    assert not (tmp_path/"downloads").exists()


def test_bulk_grd_scope_first(tmp_path,plan):
    result=bulk.run(tmp_path,plan,mode="download",scope="GRD",authorize_download=True,max_download_bytes=50000,
                    min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,
                    opener=opener([Response(archive(product(GRD)))],[]))
    assert result["metrics"]["selected_products"]==result["metrics"]["verified_this_run"]==1


def test_bulk_live_uuid_changed_blocks(tmp_path,plan):
    def changed(p):
        return cdse.normalize(p,raw_catalogue(p.scene_id,Id="99999999-1111-2222-3333-444444444444"))
    r=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,lookup=changed,opener=no_network)
    assert all(x["status"]=="live_catalogue_blocked" for x in r["records"])


def test_bulk_existing_pilot_reuses_verified_zip(tmp_path,plan):
    from test_sentinel1_acquisition import make_plan, catalogue
    pilot=make_plan(acq.filesystem_root(tmp_path))
    p=planning.parse_plan(tmp_path,pilot)[1][0]
    raw=safe_bytes(p)
    acquisition.run(tmp_path,pilot,mode="download",authorize_download=True,max_download_bytes=30000,
                    lookup=lambda x:cdse.normalize(x,catalogue(x)),tokens=Token(),
                    opener=opener([Response(raw)],[]))
    r=bulk.run(tmp_path,plan,mode="download",scope="GRD",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,lookup=no_network,opener=no_network)
    assert r["metrics"]["existing_pilot_verified"]==1
    assert r["metrics"]["transferred_payload_bytes"]==0
    assert not (tmp_path/"downloads/sentinel1/bulk/grd").exists()


def test_bulk_completed_failed_checkpoint_reaudit_without_redownload(tmp_path,plan):
    r=bulk.run(tmp_path,plan,mode="download",scope="GRD",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,
               opener=opener([Response(b"not a ZIP")],[]))
    assert r["metrics"]["failed_products"]==1
    status=bulk.run(tmp_path,plan,mode="status")
    assert status["records"][0]["status"]=="staged_complete_unverified"
    second=bulk.run(tmp_path,plan,mode="download",scope="GRD",authorize_download=True,max_download_bytes=50000,
                    min_free_bytes=planning.RESERVE,lookup=revalidate,opener=no_network)
    assert second["metrics"]["failed_products"]==1
    assert second["metrics"]["transferred_payload_bytes"]==0


def test_bulk_recovers_authentication_and_continues(tmp_path,plan,monkeypatch):
    for key in ("CDSE_ACCESS_TOKEN","CDSE_REFRESH_TOKEN","CDSE_USERNAME","CDSE_PASSWORD","CDSE_TOTP"):
        monkeypatch.delenv(key,raising=False)
    calls=[]
    clock=[0]
    def request(data):
        calls.append(data["grant_type"])
        if data["grant_type"]=="refresh_token":
            raise cdse.TokenRejected("expired session")
        return dict(access_token="synthetic",refresh_token="synthetic-refresh",expires_in=100)
    tokens=cdse.Tokens(request=request,clock=lambda:clock[0],load_credentials=lambda:("name","password"))
    from contextlib import contextmanager
    @contextmanager
    def open_product(p,token,headers):
        yield Response(archive(p))
        clock[0]+=200
    r=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,tokens=tokens,lookup=revalidate,opener=open_product)
    assert [x["status"] for x in r["records"]]==["verified_archive","verified_archive"]
    assert calls==["password","refresh_token","password"]


def test_bulk_auth_failure_deferred_then_resume(tmp_path,plan,capsys):
    class BadToken:
        def get(self,force=False):
            raise cdse.AuthenticationError("CDSE token grant rejected (HTTP 400)")
    r=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,tokens=BadToken(),lookup=revalidate,opener=no_network)
    assert [x["status"] for x in r["records"]]==["authentication_failed","deferred_authentication"]
    assert "HTTP 400" in capsys.readouterr().out
    assert r["metrics"]["transferred_payload_bytes"]==0
    r=bulk.run(tmp_path,plan,mode="download",authorize_download=True,max_download_bytes=50000,
               min_free_bytes=planning.RESERVE,tokens=Token(),lookup=revalidate,
               opener=opener([Response(archive(product(n))) for n in (GRD,SLC)],[]))
    assert r["metrics"]["verified_this_run"]==2
