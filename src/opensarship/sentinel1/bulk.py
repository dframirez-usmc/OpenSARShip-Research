"""Original OpenSARShip v1/v2 source-product acquisitions (archive-first).

The canonical roster is authoritative; catalogue discovery pins exact UUIDs.
Archive-only retention permits corpus-scale transfer without a second full
raster copy. An immutable SAFE inventory verifies all ZIP members in place.
"""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import time
from uuid import UUID, uuid4
import zipfile

from .. import acquisition as acq, dataset_model, vtor_canonical
from ..ossdd.acquisition import check_file, directory
from ..products import SENTINEL1_PATTERN, PRODUCT_TYPE_MAP, POLARIZATION_MAP
from ..split_exports import digest, read_json, require, write_json, verify_manifest
from ..runtime import progress, counted_operation
from . import acquisition, cdse, safe
from .planning import Product, free_space, RESERVE, paths as pilot_paths

PLAN_SCHEMA = "opensarship-sentinel1-bulk-plan-v1"
SUPPLEMENTAL_PLAN_SCHEMA = "opensarship-sentinel1-supplemental-plan-v1"
RECEIPT_SCHEMA = "opensarship-sentinel1-bulk-archive-v1"
MIN_FREE_BYTES = 10_000_000_000
DATASETS = {"OpenSARShip-1", "OpenSARShip-2", "OpenSARShip-uint8"}
RELATIONS = ("source_products", "observations", "source_records", "source_files")


def _plain_manifest(path, schema, only=None):
    acq.check_plain(path)
    require(path.is_dir(), "Expected immutable artifact directory")
    for p in path.iterdir():
        acq.check_plain(p)
    return verify_manifest(path, schema, only=only)


def _model_path(root, model):
    family = directory(root, "enhancements", "vtor", "models", "canonical")
    if model is None:
        require(family.is_dir(), "Canonical VTOR model directory is missing")
        candidates = sorted(p for p in family.iterdir() if p.is_dir() and
                            len(p.name) == 64 and all(c in "0123456789abcdef" for c in p.name))
        require(len(candidates) == 1, "Specify exact --canonical-model (zero or multiple canonical models found)")
        model = candidates[0]
    model = acq.filesystem_path(root / Path(model))
    require(model.parent == family, "Use an exact enhancements/vtor/models/canonical/<identity> directory")
    return model


def roster(root, model=None):
    """Read exactly the source-product relation and its v1/v2 provenance, not OSSDD."""
    import pyarrow.parquet as pq
    root = acq.filesystem_root(Path(root))
    model = _model_path(root, model)
    m = _plain_manifest(model, dataset_model.SCHEMA)
    ids = m["identity"]
    require(ids["mode"] == "canonical" and set(ids["components"]) == {"canonical"},
            "Expected canonical-only VTOR model")
    canonical_ref = ids["components"]["canonical"]
    canonical = directory(root, *acq.safe_parts(canonical_ref["path"]))
    require(canonical.parent == directory(root, "enhancements", "vtor", "canonical", vtor_canonical.VERSION),
            "Canonical component outside expected family")
    canonical_sha = acq.hash_file(canonical / "manifest.json")
    require(canonical_sha == canonical_ref["sha256"], "Canonical manifest hash differs")
    cm = _plain_manifest(canonical, vtor_canonical.SCHEMA, only=[n+".parquet" for n in RELATIONS])
    def read(name, columns):
        table = pq.read_table(canonical / (name+".parquet"), columns=columns)
        require(table.num_rows == cm["counts"][name], "Canonical relation count differs")
        return table.to_pylist()
    products = read("source_products", ["scene_id", "data_take_group_id", "product_type"])
    require(bool(products) and len({p["scene_id"] for p in products}) == len(products),
            "Empty or duplicate canonical product roster")
    identities = {p["scene_id"]: p for p in products}
    datasets, counts = defaultdict(set), defaultdict(int)
    observations = read("observations", ["observation_id","scene_id"])
    obs = {r["observation_id"]:r["scene_id"] for r in observations}
    require(len(obs) == len(observations) and set(obs.values()) <= set(identities), "Invalid canonical observation roster")
    records = read("source_records", ["observation_id","dataset"])
    require(len(records) == len(obs) and {r["observation_id"] for r in records} == set(obs),
            "Canonical observation ancestry differs")
    for r in records:
        require(r["dataset"] in DATASETS, "Unexpected canonical dataset")
        name = obs[r["observation_id"]]
        datasets[name].add(r["dataset"])
        counts[name] += 1
    # Includes products which have only source files, not observation XML.
    for r in read("source_files", ["dataset","relative_path"]):
        require(r["dataset"] in DATASETS, "Unexpected canonical file dataset")
        matches = set(acq.safe_parts(r["relative_path"])).intersection(identities)
        require(len(matches) <= 1, "Ambiguous canonical product path")
        for name in matches:
            datasets[name].add(r["dataset"])
    rows = []
    for name, p in identities.items():
        match = SENTINEL1_PATTERN.fullmatch(name)
        require(match is not None and match["processing_level"] == "1" and
                PRODUCT_TYPE_MAP[match["product_code"]] == p["product_type"], "Invalid canonical source product identity")
        rows.append(dict(scene_id=name, product_type=p["product_type"], mode=match["acquisition_mode"],
                         polarizations=list(POLARIZATION_MAP[match["polarization_code"]]),
                         data_take_group_id=p["data_take_group_id"], datasets=sorted(datasets[name]),
                         canonical_observations=counts[name]))
    rows.sort(key=lambda r: (r["product_type"] != "GRD",r["scene_id"]))
    # Recheck the four relations and parent link after reading.
    _plain_manifest(canonical, vtor_canonical.SCHEMA, only=[n+".parquet" for n in RELATIONS])
    require(acq.hash_file(canonical/"manifest.json")==canonical_sha, "Canonical parent changed")
    parent = dict(model_path=model.relative_to(root).as_posix(),
                  model_manifest_sha256=acq.hash_file(model/"manifest.json"),
                  canonical_path=canonical.relative_to(root).as_posix(),
                  canonical_manifest_sha256=canonical_sha)
    return parent, rows


def _plan_family(root, create=False, *, supplemental=False):
    return directory(root, "enhancements", "sentinel1", "supplemental_plans" if supplemental else "bulk_plans", create=create)


def _validate_catalogue_rows(rows, records):
    require(len(records) == len(rows) and [r["scene_id"] for r in records] == [r["scene_id"] for r in rows],
            "Catalogue roster differs from canonical product roster")
    uuids = defaultdict(list)
    for rec in records:
        if rec["status"] != "eligible":
            continue
        entry = rec["record"]
        require(str(UUID(entry["id"])) == entry["id"] and entry["name"] == rec["scene_id"]+".SAFE" and
                entry["online"] is True and type(entry["content_length"]) is int and entry["content_length"] > 0,
                "Invalid eligible catalogue row")
        uuids[entry["id"]].append(rec)
    for matches in uuids.values():
        if len(matches) > 1:
            for rec in matches:
                rec["status"] = "blocked"
                rec["reasons"].append("uuid_also_assigned_to_other_scene")


def discover(root, model=None, *, lookup=cdse.discover, workers=4):
    """Public exact-name metadata only. Missing/ambiguous rows remain explicit."""
    root = acq.filesystem_root(Path(root))
    parent, rows = roster(root, model)
    require(type(workers) is int and 1<=workers<=4, "Catalogue workers must be 1–4")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        records = list(progress(pool.map(lookup, [r["scene_id"] for r in rows]),
                                total=len(rows), desc="Resolve exact CDSE source products"))
    _validate_catalogue_rows(rows, records)
    ident = dict(schema=PLAN_SCHEMA, canonical=parent, roster_sha256=digest(rows), catalogue_sha256=digest(records))
    family = _plan_family(root, True)
    dest = family / digest(ident)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=family, prefix=".stage-") as tmp:
            stage = Path(tmp)/dest.name
            stage.mkdir()
            write_json(stage/"roster.json", rows)
            write_json(stage/"catalogue.json", records)
            files = {p.name:acq.hash_file(p) for p in stage.iterdir()}
            write_json(stage/"manifest.json",dict(schema=PLAN_SCHEMA,identity=ident,
                       identity_sha256=stage.name,files=files))
            verify_manifest(stage, PLAN_SCHEMA)
            acq.publish_directory(stage, dest)
    return dest, open_plan(root, dest)


def open_plan(root, path):
    root = acq.filesystem_root(Path(root))
    path = acq.filesystem_path(root/Path(path))
    require(path.parent == _plan_family(root), "Use exact enhancement bulk-plan directory")
    m = _plain_manifest(path, PLAN_SCHEMA)
    require(set(m["files"]) == {"roster.json","catalogue.json"}, "Unexpected bulk plan files")
    rows, records = read_json(path/"roster.json"),read_json(path/"catalogue.json")
    ident = m["identity"]
    require(ident["roster_sha256"] == digest(rows) and ident["catalogue_sha256"] == digest(records),
            "Bulk plan records differ")
    parent = ident["canonical"]
    # Resolve only the exact original model and verify its roster again.
    live_parent, live_rows = roster(root, parent["model_path"])
    require(live_parent == parent and live_rows == rows, "Bulk plan canonical roster differs")
    before = digest(records)
    _validate_catalogue_rows(rows, records)
    require(digest(records) == before, "Bulk plan catalogue UUID collision")
    return dict(parent=parent, rows=rows, records=records, path=path,
                plan_sha256=acq.hash_file(path/"manifest.json"))


def summary(plan):
    pairs=list(zip(plan["rows"],plan["records"]))
    eligible=[(a,b) for a,b in pairs if b["status"]=="eligible"]
    sizes={p:sum(b["record"]["content_length"] for a,b in eligible if a["product_type"]==p) for p in ("GRD","SLC")}
    return dict(canonical_source_products=len(pairs),grd_products=sum(a["product_type"]=="GRD" for a,b in pairs),
                slc_products=sum(a["product_type"]=="SLC" for a,b in pairs),
                eligible_products=len(eligible),blocked_products=len(pairs)-len(eligible),
                catalogue_bytes=sum(sizes.values()),catalogue_grd_bytes=sizes["GRD"],catalogue_slc_bytes=sizes["SLC"],
                products_v1=sum("OpenSARShip-1" in a["datasets"] for a,b in pairs),
                products_v2=sum("OpenSARShip-2" in a["datasets"] for a,b in pairs),
                products_unattributed=sum(not a["datasets"] for a,b in pairs))


def _product(row, cat):
    e=cat["record"]
    return Product(row["scene_id"],e["id"],0,e["content_length"])


def _folder(root, product, create=False, *, supplemental=False):
    kind=PRODUCT_TYPE_MAP[SENTINEL1_PATTERN.fullmatch(product.scene_id)["product_code"]].lower()
    return directory(root,"downloads","sentinel1","supplemental" if supplemental else "bulk",kind,create=create)


def _plan_ref(root, plan):
    return dict(path=plan["path"].relative_to(root).as_posix(),manifest_sha256=plan["plan_sha256"])


def verify_receipt(root, folder, product, *, full=False,supplemental=False):
    """Quick reuse validates immutable receipt/checkpoint/size. Full replay rehashes ZIP and every member."""
    acq.check_plain(folder)
    archive=folder/product.archive_name
    rp, ip, tp=folder/"receipt.json",folder/"inventory.json",folder/"transfer.json"
    require({x.name for x in folder.iterdir()}=={archive.name,rp.name,ip.name,tp.name},
            "Bulk archive folder contains unexpected entries")
    for p in (archive,rp,ip,tp):
        check_file(p)
    r, inv, state=read_json(rp),read_json(ip),read_json(tp)
    require(r["schema"]==RECEIPT_SCHEMA and r["scene_id"]==product.scene_id and r["uuid"]==product.uuid and
            r["receipt_sha256"]==digest({k:v for k,v in r.items() if k!="receipt_sha256"}),
            "Bulk archive receipt identity differs")
    require(archive.is_file() and archive.stat().st_size==r["archive_bytes"] and
            state["schema"]==acquisition.PART_SCHEMA and state["complete"] is True and
            state["scene_id"]==product.scene_id and state["uuid"]==product.uuid and
            state["bytes"]==state["total"]==r["archive_bytes"] and state["sha256"]==r["archive_sha256"] and
            digest(state)==r["transfer_sha256"],"Bulk archive checkpoint or size differs")
    require(acq.hash_file(ip)==r["inventory_file_sha256"] and inv["schema"]==safe.ARCHIVE_INVENTORY_SCHEMA and
            inv["scene_id"]==product.scene_id and inv["uuid"]==product.uuid and
            inv["archive_sha256"]==r["archive_sha256"] and inv["inventory_sha256"]==digest(inv["files"]),
            "Bulk SAFE inventory differs")
    origin = directory(root,*acq.safe_parts(r["plan"]["path"]))
    require(origin.parent==_plan_family(root,supplemental=supplemental) and acq.hash_file(origin/"manifest.json")==r["plan"]["manifest_sha256"],
            "Bulk archive source plan differs")
    pm=_plain_manifest(origin, SUPPLEMENTAL_PLAN_SCHEMA if supplemental else PLAN_SCHEMA)
    records=read_json(origin/"catalogue.json")
    require(pm["identity"]["catalogue_sha256"]==digest(records) and
            sum(x["scene_id"]==product.scene_id and x["status"]=="eligible" and
                x["record"]["id"]==product.uuid for x in records)==1,"Archive source plan lacks eligible product")
    live=r["live_catalogue"]
    require(live["status"]=="eligible" and live["scene_id"]==product.scene_id and
            live["record"]["id"]==product.uuid and live["record"]["name"]==product.safe_name and
            live["record"]["provider_checksums"]==r["provider_checksums"], "Live catalogue receipt differs")
    if full:
        sha, compared=acquisition.archive_hashes(archive,r["provider_checksums"])
        require(sha==r["archive_sha256"] and compared==r["provider_checksum_comparison"],
                "Bulk archive hash differs")
        require(safe.audit_archive(archive,product,sha)==inv,"Bulk SAFE archive inventory differs")
    return r


def acquire_one(root, plan, product, cat, tokens, budget, reserve, restart_partial=False,
                opener=cdse.open_download, sleep=time.sleep, *, supplemental=False):
    """Preserve incomplete/failed archives, atomically publish verified original ZIP."""
    with acquisition.product_lock(root,product):
        parent=_folder(root,product,True,supplemental=supplemental)
        final, partial=parent/product.uuid,parent/(".partial-"+product.uuid)
        if final.exists() or final.is_symlink():
            return verify_receipt(root, final, product,supplemental=supplemental)
        if partial.exists() or partial.is_symlink():
            acq.check_plain(partial)
            require(partial.is_dir(),"Invalid bulk partial directory")
            if (partial/"receipt.json").exists():
                # Crash recovery after the verified receipt was written.
                part=partial/(product.archive_name+".part")
                if part.exists() and not (partial/product.archive_name).exists():
                    part.rename(partial/product.archive_name)
                verified=verify_receipt(root,partial,product,full=True,supplemental=supplemental)
                acq.publish_directory(partial,final)
                return verified
            # Only an explicitly requested restart abandons prior bytes,
            # including complete but unverified transfers. Default retries
            # re-audit complete checkpoints without downloading them again.
            if restart_partial:
                partial.rename(parent/(".abandoned-"+product.uuid+"-"+uuid4().hex))
        partial.mkdir(exist_ok=True)
        part=partial/(product.archive_name+".part")
        state_path=partial/"transfer.json"
        inv_path=partial/"inventory.json"
        require({p.name for p in partial.iterdir()} <= {part.name,state_path.name,inv_path.name},
                "Unexpected staged archive entries; inspect preserved partial")
        state=acquisition.transfer(part,state_path,product,tokens,budget,opener=opener,sleep=sleep,reserve_bytes=reserve)
        sha,compared=acquisition.archive_hashes(part,cat["record"]["provider_checksums"])
        require(sha==state["sha256"] and part.stat().st_size==state["bytes"],"Completed archive differs from checkpoint")
        inv=safe.audit_archive(part,product,sha)
        if inv_path.exists() or inv_path.is_symlink():
            check_file(inv_path)
            require(read_json(inv_path)==inv,"Staged SAFE inventory differs")
        else:
            acquisition.atomic_json(inv_path,inv)
        receipt=dict(schema=RECEIPT_SCHEMA, scene_id=product.scene_id, uuid=product.uuid,
                     plan=_plan_ref(root,plan), acquired_utc=cdse.now(),endpoint=cdse.download_url(product),
                     archive_bytes=state["bytes"],archive_sha256=sha,transfer_sha256=digest(state),
                     catalogue_content_bytes=cat["record"]["content_length"],live_catalogue=cat,
                     provider_checksums=cat["record"]["provider_checksums"],provider_checksum_comparison=compared,
                     inventory_file_sha256=acq.hash_file(inv_path))
        receipt["receipt_sha256"]=digest(receipt)
        acquisition.atomic_json(partial/"receipt.json",receipt)
        part.rename(partial/product.archive_name)
        acq.publish_directory(partial,final)
        return receipt


def _status(row, cat, status, **kwargs):
    return dict(scene_id=row["scene_id"],product_type=row["product_type"],status=status,
                catalogue_status=cat["status"],**kwargs)


@counted_operation
def run(root, plan_path, *, mode="status", scope="all", authorize_download=False,
        max_download_bytes=None, min_free_bytes=MIN_FREE_BYTES, prompt_auth=False,
        restart_partial=False, tokens=None, lookup=cdse.lookup, opener=cdse.open_download,
        sleep=time.sleep, fresh=False, supplemental=False):
    """Per-product progress; preserve successes and continue independent blocked/failed entries."""
    root=acq.filesystem_root(Path(root))
    require(mode in ("status","offline","download") and scope in ("all","GRD","SLC"),"Invalid bulk mode/scope")
    require(type(min_free_bytes) is int and min_free_bytes>=RESERVE,"Require minimum filesystem free-space reserve")
    if mode=="download":
        require(authorize_download is True,"Bulk transfer requires explicit authorization")
        total=acquisition.Budget(max_download_bytes)
    else:
        require(not (authorize_download or max_download_bytes is not None or prompt_auth or restart_partial or tokens is not None),
                "Transfer options require download mode")
        total=None
    if supplemental:
        from . import supplemental as sp
        require(not fresh,"Supplemental download requires live exact-identity revalidation")
        plan=sp.open_plan(root,plan_path)
    else:plan=open_plan(root,plan_path)
    result=[]
    auth_failed=False
    selected=[(r,c) for r,c in zip(plan["rows"],plan["records"]) if scope=="all" or r["product_type"]==scope]
    for index,(row,cat) in enumerate(selected,1):
        if mode=="download":
            print(f"\n{row['scene_id']} | START | done {index-1:,}/{len(selected):,}",flush=True)
        if cat["status"]!="eligible":
            result.append(_status(row,cat,"catalogue_blocked"))
            continue
        p=_product(row,cat)
        folder=_folder(root,p,supplemental=supplemental)/p.uuid
        partial=folder.parent/(".partial-"+p.uuid)
        try:
            if folder.exists() or folder.is_symlink():
                r=verify_receipt(root,folder,p,full=mode=="offline",supplemental=supplemental)
                result.append(_status(row,cat,"verified_archive" if mode=="offline" else "cached_receipt_not_rehashed",
                    archive_bytes=r["archive_bytes"],archive_sha256=r["archive_sha256"]))
                if mode=="download":
                    print("Already acquired: verified receipt and file size; no transfer",flush=True)
                continue
            # Reuse older pilot acquisition without copying or changing its
            # separate v0.21 lineage; verify original receipt and SAFE afresh.
            if row["product_type"]=="GRD" and not supplemental:
                old=pilot_paths(root,p)[0]
                if old.exists() or old.is_symlink():
                    acq.check_plain(old)
                    check_file(old/"receipt.json")
                    old_receipt=read_json(old/"receipt.json")
                    old_product=Product(**old_receipt["product"])
                    require(old_product.scene_id==p.scene_id and old_product.uuid==p.uuid,
                            "Existing pilot archive product identity differs")
                    r,_=acquisition.verify_published(root,old,old_product,old_receipt["parent"])
                    result.append(_status(row,cat,"existing_pilot_verified",
                        archive_bytes=r["archive_bytes"],archive_sha256=r["archive_sha256"]))
                    continue
            if mode!="download":
                status="not_downloaded"
                if partial.exists() or partial.is_symlink():
                    acq.check_plain(partial)
                    check_file(partial/"transfer.json")
                    checkpoint=partial/"transfer.json"
                    status="staged_complete_unverified" if checkpoint.is_file() and read_json(checkpoint).get("complete") is True else "partial"
                result.append(_status(row,cat,status))
                continue
            # A new catalogue plan must not silently acquire a different UUID
            # for an already retained full scene name.
            for family in (_folder(root,p),_folder(root,p,supplemental=True), directory(root,"downloads","sentinel1","grd")):
                for retained in family.glob("*/"+p.archive_name):
                    require(retained.parent.name==p.uuid,"Previously retained scene has a different catalogue UUID")
                for retained in family.glob(".partial-*/"+p.archive_name+".part"):
                    require(retained.parent.name==".partial-"+p.uuid,"Previously staged scene has a different catalogue UUID")
            live = cat if fresh else lookup(p)
            if live["status"]!="eligible":
                result.append(_status(row,cat,"live_catalogue_blocked"))
                continue
            require(live["record"]["id"]==p.uuid and live["record"]["name"]==p.safe_name,"Live product identity differs")
            # An estimate does not cover all ZIP representations. Actual reads
            # are capped by the smaller payload budget and current disk capacity.
            capacity=max(0,min(total.remaining,free_space(folder.parent)-min_free_bytes))
            # Completed staged transfer can be audited without another byte.
            state=None
            if partial.exists() or partial.is_symlink():
                acq.check_plain(partial)
                require(partial.is_dir(),"Invalid bulk partial directory")
                check_file(partial/"transfer.json")
                if (partial/"transfer.json").is_file():
                    state=read_json(partial/"transfer.json")
                    require(isinstance(state,dict) and type(state.get("bytes")) is int and state["bytes"]>=0,
                            "Invalid staged checkpoint")
            complete=state is not None and state.get("complete") is True and not restart_partial
            if complete:
                minimum=0
            else:
                minimum=max(1,live["record"]["content_length"]-(state["bytes"] if state and not restart_partial else 0))
            if capacity<minimum:
                result.append(_status(row,cat,"deferred_capacity_or_budget",estimated_remaining_bytes=minimum))
                continue
            if auth_failed and not complete:
                print("Deferred: authentication unavailable; rerun the same plan",flush=True)
                result.append(_status(row,cat,"deferred_authentication"))
                continue
            if tokens is None:
                tokens=cdse.Tokens(prompt=prompt_auth)
            if not complete:
                try:
                    tokens.get()
                except cdse.ServiceError as exc:
                    auth_failed=True
                    print("Authentication failed: "+str(exc),flush=True)
                    result.append(_status(row,cat,"authentication_failed",error_type=type(exc).__name__))
                    continue
            local=acquisition.Budget(max(1,capacity))
            try:
                r=acquire_one(root,plan,p,live,tokens,local,min_free_bytes,restart_partial,opener,sleep,supplemental=supplemental)
            finally:
                total.consume(local.used)
            result.append(_status(row,cat,"verified_archive",archive_bytes=r["archive_bytes"],archive_sha256=r["archive_sha256"]))
        except cdse.AuthenticationError as exc:
            auth_failed=True
            print("Authentication failed during transfer: "+str(exc),flush=True)
            result.append(_status(row,cat,"authentication_failed",error_type=type(exc).__name__))
        except (cdse.ServiceError, ValueError, OSError, zipfile.BadZipFile, KeyError, RuntimeError) as exc:
            # Sanitized transport errors; do not persist arbitrary exception strings.
            # CDSE ServiceError messages are sanitized at the transport boundary.
            detail=str(exc) if isinstance(exc,(cdse.ServiceError,ValueError,zipfile.BadZipFile)) else type(exc).__name__
            detail=" ".join(detail.split())[:300]
            print("Preserved product for review: "+p.scene_id+" | "+detail,flush=True)
            result.append(_status(row,cat,"failed_preserved",error_type=type(exc).__name__))
    if mode=="download":
        print(f"Archive processing | COMPLETE | done {len(result):,}/{len(selected):,}",flush=True)
    metrics=dict(**(sp.summary(plan) if supplemental else summary(plan)),selected_products=len(result),
                 verified_this_run=sum(r["status"]=="verified_archive" for r in result),
                 cached_receipt_products=sum(r["status"]=="cached_receipt_not_rehashed" for r in result),
                 existing_pilot_verified=sum(r["status"]=="existing_pilot_verified" for r in result),
                 deferred_products=sum(r["status"].startswith("deferred_") for r in result),
                 failed_products=sum(r["status"] in ("failed_preserved","authentication_failed","live_catalogue_blocked") for r in result),
                 archive_bytes=sum(r.get("archive_bytes",0) for r in result),
                 transferred_payload_bytes=total.used if total is not None else 0,
                 free_bytes=free_space(directory(root,"downloads","sentinel1")),verified_registrations=0)
    metrics["available_archive_receipts"] = (metrics["verified_this_run"] +
        metrics["cached_receipt_products"] + metrics["existing_pilot_verified"])
    metrics["remaining_selected_products"] = len(result) - metrics["available_archive_receipts"]
    return dict(metrics=metrics,records=result,local=dict(plan=acq.ordinary_path(plan["path"])),
                plan_sha256=plan["plan_sha256"])
