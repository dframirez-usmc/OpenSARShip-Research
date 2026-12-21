"""Notebook queries with explicit scope and source identifiers."""
import json
from pathlib import Path
import re
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import vtor, vtor_vessel as vessel, vtor_associations as ledger
from .split_exports import require, read_partition
from . import vtor_build as vb


class Catalog:
    """Read a verified, immutable snapshot. Legacy four-layer callers retain their API."""

    def __init__(self, directory, parents=None, *, expected_sha256=None):
        self.snapshot = None
        if parents is None:
            path = vb.acq.filesystem_path(directory)
            require(path.parent.name == "snapshots" and path.parent.parent.name == "vtor"
                    and path.parents[2].name == "enhancements", "Expected a VTOR snapshot directory")
            if expected_sha256 is not None:
                require(vb.fingerprint(path) == expected_sha256, "Snapshot fingerprint differs")
            self.snapshot = path
            self.index, self.paths = vb.components(path.parents[3], path)
            self.parents = vessel.Parents(**{k:self.paths[k] for k in ("structural","identity","graph")})
            self.directory = self.paths["vessel"]
        else:
            require(expected_sha256 is None, "Expected a snapshot for digest verification")
            self.directory, self.parents = Path(directory), parents
            vessel.check_inputs(self.directory, parents)
            self.paths = dict(vars(parents), vessel=self.directory)

    @classmethod
    def from_snapshot(cls, directory, *, expected_sha256=None):
        return cls(directory, expected_sha256=expected_sha256)

    @classmethod
    def from_rebuild(cls, root=None, run=None, version="unsplit_v1"):
        """Pin an exact successful rebuild, or the newest successful report for this version."""
        root = Path(root or Path.cwd()).resolve()
        if root.name == "notebooks":
            root = root.parent
        if run is None:
            reports = root/"reports/validation"
            for path in sorted(reports.glob("*/validation_report.json"), reverse=True):
                if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", path.parent.name):
                    continue
                vb.acq.check_plain(path.parent)
                vb.acq.check_plain(path)
                report = vb.read_json(path)
                if (report.get("profile"), report.get("state"), report.get("enhancement_version")) == (
                        "vtor-rebuild", "PASSED", version):
                    run = path.parent.name
                    break
            require(run, "No successful VTOR rebuild found. Run python tools/validate_release.py")
        report, step = vb.receipt(root, version, run, "vtor-rebuild")
        hashes = step["digests"]
        path = vb.select(root/"enhancements/vtor/snapshots", hashes["snapshot"])
        catalog = cls.from_snapshot(path, expected_sha256=hashes["snapshot"])
        relations = catalog.index["relations"]
        require(step["local"]["relations"] == {k:v["rows"] for k,v in relations.items()}
                and step["metrics"]["relations_verified"] == len(relations)
                and all(hashes.get(k) == v["sha256"] for k,v in catalog.index["components"].items())
                and vb.read_json(catalog.paths["measurements"]/"manifest.json")["identity"]["enhancement_version"] == version,
                "Rebuild receipt differs from the verified snapshot")
        catalog.run_id, catalog.commit = run, report["commit"]
        return catalog

    def target(self, target_id):
        """Collect evidence without multiplying rows across distinct grains."""
        require(len(self._one("structural.observations", "observation_id", target_id)) == 1, "Unknown target")
        return dict(source=self.source_evidence(target_id), enhancements=self.enhancement_evidence(target_id),
                    rasters=self._one("structural.rasters", "observation_id", target_id))

    def raster_path(self, raster_id, *, mask=False):
        """Resolve a native image, derived raster or mask and verify its bytes on demand."""
        require(self.snapshot is not None, "Raster paths require a snapshot")
        rows = self._one("structural.rasters", "raster_id", raster_id)
        require(len(rows) == 1, "Unknown raster")
        row = rows.iloc[0]
        relative, expected = (row.mask_path, row.mask_sha256) if mask else (row.relative_path, row.sha256)
        require(isinstance(relative, str) and bool(relative), "No associated mask")
        base = self.snapshot.parents[3]
        path = base/vtor.safe_relative(relative)
        family = base/("dataset" if row.kind == "native" else "enhancements/imagery")
        require(path.resolve().is_relative_to(family.resolve()), "Raster outside its source directory")
        vb.acq.check_plain(path)
        require(vb.sha256_file(path) == expected, "Raster checksum differs")
        return Path(vb.acq.ordinary_path(path))

    def read(self, table, columns=None, filters=None):
        if "." in table:
            layer, table = table.split(".", 1)
            require(layer in self.paths and layer in vb.LAYERS and table in vb.LAYERS[layer].SPECS,
                    "Unknown relation")
        else:
            # Preserve the original lookup order for ambiguous legacy aliases.
            layer = next((k for k in ("vessel", "structural", "graph", "identity")
                          if table in vb.LAYERS[k].SPECS), None)
            if layer is None:
                raise KeyError(table)
        # Empty candidate relations can have Arrow null-typed keys. Applying
        # an IN predicate to those columns is undefined in Arrow.
        if self.snapshot is not None and self.index["relations"][layer+"."+table]["rows"] == 0:
            filters = None
        return pd.read_parquet(self.paths[layer]/(table+".parquet"), columns=columns, filters=filters)

    def all_targets(self):
        """One row per source target, including omissions and targets without a membership."""
        return self.read("structural.observations").rename(columns={"observation_id": "target_id"})

    def graph(self, *, node_types=None):
        """Materialize only on explicit request. Verify the induced keyed topology."""
        return vessel.load_graph(self.directory, self.parents, node_types=node_types, check=True)

    def measurements(self, *, columns=None, filters=None):
        """Project the processing cohort and decode only requested nested records."""
        require(self.snapshot is not None, "Measurements require a snapshot")
        directory = self.paths["measurements"]
        require(vb.fingerprint(directory) == self.index["components"]["measurements"]["sha256"],
                "Measurement parent changed")
        if columns is None and filters is None:
            return read_partition(directory, "all")[0]
        manifest = vb.verify_manifest(directory, vb.measurements.SCHEMA, only=["all.parquet"])
        data = pq.read_table(directory/"all.parquet", columns=columns, filters=filters).to_pandas(types_mapper=pd.ArrowDtype)
        for column in manifest["json_columns"]:
            if column in data:
                data[column] = [json.loads(v) if isinstance(v, str) else None for v in data[column]]
        return data

    def enhancement_evidence(self, target_id):
        """Trace target, native images, exclusions and provisional directions at their own grains."""
        require(self.snapshot is not None, "Enhancement evidence requires a snapshot")
        rows = {name: self._one(name, "observation_id", target_id) for name in (
            "metadata.target_features", "metadata.class_claims", "metadata.class_completions",
            "metadata.static_completions", "metadata.completion_donors", "metadata.task_decisions",
            "metadata.label_omissions", "metadata.image_eligibility", "raster.orientation_labels",
            "raster.raster_transforms", "recovery.directional_observations", "recovery.measurement_quality")}
        require(len(rows["metadata.target_features"]) == 1, "Unknown target")
        images = rows["metadata.image_eligibility"].image_id.tolist()
        rows["metadata.decision_reasons"] = self.read("metadata.decision_reasons", filters=[
            [("entity_kind","=","target"), ("entity_id","=",target_id)],
            [("entity_kind","=","image"), ("entity_id","in",images)]])
        for table, key in (("raster.channel_statistics","image_id"),
                           ("recovery.directional_image_candidates","source_image_id")):
            rows[table] = self.read(table, filters=[(key,"in",images)])
        for name in ("matched_frame_validation", "location_donor_candidates"):
            rows["recovery."+name] = self.read("recovery."+name, filters=[
                [(key,"=",target_id)] for key in vb.recovery.PAIR])
        return rows

    def _one(self, table, field, value):
        return self.read(table, filters=[(field, "==", value)])

    def review_snapshot(self, additions, *, history=None, version="1", authorize=False):
        """Return a new typed ledger and active decisions without updating this catalog.

        A caller can keep the first table for append-only replay. Only source keys
        from verified, single-key evidence relations can justify an addition.
        """
        prior = history if history is not None else pq.read_table(self.directory/"review_history.parquet")
        require(prior.schema == vessel.schema("review_history"), "Unexpected decision history schema")
        updated = pa.concat_tables([prior, pa.Table.from_pylist(list(additions), schema=prior.schema)])
        rows = updated.to_pylist()
        by_table = {}
        for row in rows:
            name = row["evidence_table"]
            require(name in vtor.KEYS or name in {"pair_reviews", "components"}, "Invalid review evidence")
            if name not in by_table:
                key = {"pair_reviews": "pair_id", "components": "component_id"}.get(name, vtor.KEYS.get(name))
                by_table[name] = set(self.read(name, [key])[key])
            require(row["evidence_key"] in by_table[name], "Unresolved review evidence")
        def index(name):
            return vtor.index(pq.read_table(self.parents.structural/(name+".parquet")).to_pylist(), vtor.KEYS[name])
        base = pq.read_table(self.directory/"associations.parquet").to_pylist()
        entities = (index("observations"), index("vessel_times"), index("vessels"))
        # Validate every version even if the caller only wants to inspect one.
        for other in {r["curation_version"] for r in rows} - {version}:
            ledger.replay(base + rows, *entities, version=other, authorize=authorize)
        active = ledger.replay(base + rows, *entities, version=version, authorize=authorize)
        return updated, pa.Table.from_pylist(active, schema=vessel.schema("associations"))

    def targets(self, *, scope):
        """The current curation has no adjudications. Keep empty accepted results typed."""
        require(scope in {"candidate", "accepted"}, "Choose candidate or accepted scope")
        links = self._one("associations", "status", scope)
        def pairs(role, child, parent):
            return links.loc[links.relation.eq(role), ["child_id", "parent_id", "association_id"]].rename(
                columns={"child_id": child, "parent_id": parent, "association_id": role.lower()+"_link"})
        paths = pairs("TARGET_EVENT", "observation_id", "event_id").merge(
            pairs("EVENT_ENCOUNTER", "event_id", "encounter_id"), on="event_id").merge(
            pairs("ENCOUNTER_VESSEL", "encounter_id", "vessel_id"), on="encounter_id")
        obs = self.read("observations", ["observation_id", "scene_id", "product_type", "data_take_group_id",
                                        "xml_record_id", "sar_datetime_utc", "omitted"])
        return paths.merge(obs, on="observation_id").assign(scope=scope).rename(columns={"observation_id": "target_id"})

    def vessel_history(self, vessel_id, *, scope):
        """One row per product target. Positions remain source-specific."""
        df = self.targets(scope=scope)
        df = df.loc[df.vessel_id.eq(vessel_id)].copy()
        for kind in ("sar_center", "ais_reported", "ais_projected"):
            pos = self._one("position_evidence", "kind", kind).set_index("observation_id")
            df = df.join(pos[["position_id", "timestamp_utc", "latitude", "longitude"]].add_prefix(kind+"_"),
                         on="target_id", validate="many_to_one")
        return df.sort_values(["sar_datetime_utc", "event_id", "target_id"])

    def event_comparison(self, *event_ids, scope):
        df = self.targets(scope=scope)
        df = df.loc[df.event_id.isin(event_ids)]
        for table, fields in (("sar_annotations", ["manual_length_m", "head_x", "head_y", "tail_x", "tail_y"]),
                              ("sar_ais_matches", ["ais_record_id", "ais_minus_sar_s", "distance_error_m",
                                                   "length_error_m", "length_error_rate"]),
                              ("position_residuals", ["projected_to_sar_m", "original_to_sar_m", "dynamic_payload_sha256"])):
            data = self.read(table, ["observation_id"] + fields).set_index("observation_id")
            df = df.join(data, on="target_id", validate="many_to_one")
        attrs = self.read("vessel_attributes", ["observation_id", "field", "numeric_value"],
                          filters=[("field", "in", ["ais_length_m", "mt_length_overall_m", "ais_width_m", "mt_width_extreme_m"])])
        return df.join(attrs.pivot(index="observation_id", columns="field", values="numeric_value"),
                       on="target_id").sort_values(["event_id", "target_id"])

    def source_evidence(self, target_id):
        """All occurrences, including invalid or withheld values and raw XML tokens."""
        tables = {t: self._one(t, "observation_id", target_id) for t in
                  ("observations", "source_records", "sar_annotations", "sar_details", "ais_records",
                   "sar_ais_matches", "mt_snapshots", "vessel_identifiers", "vessel_attributes",
                   "position_evidence", "patches", "rasters", "raster_attempts", "position_residuals")}
        require(len(tables["observations"]) == 1, "Unknown target")
        target = tables["observations"].iloc[0]
        tables["ais_details"] = self._one("ais_details", "xml_record_id", target.xml_record_id)
        for name in ("source_products", "product_details", "product_documents", "product_bands"):
            tables[name] = self._one(name, "scene_id", target.scene_id)
        tables["data_takes"] = self._one("data_takes", "data_take_group_id", target.data_take_group_id)
        tables["metadata_sections"] = self.read("metadata_sections", filters=[
            ("document_id", "in", tables["product_documents"].document_id.tolist())]) if len(
                tables["product_documents"]) else self.read("metadata_sections").iloc[0:0]
        tables["eligibility"] = self.read("eligibility", filters=[("entity_id", "in",
                                            [target_id, *tables["rasters"].raster_id])])
        tables["static_donors"] = self._one("static_donors", "recipient_id", target_id)
        ids = tables["rasters"].raster_id.tolist()
        for table, field in (("raster_assets", "raster_id"), ("raster_bands", "raster_id"),
                             ("lineage_roles", "child_raster_id")):
            tables[table] = (self.read(table, filters=[(field, "in", ids)]) if ids
                             else vessel.schema(table).empty_table().to_pandas())
        tables["associations"] = self._one("associations", "child_id", target_id)
        tables["pair_reviews"] = self.read("pair_reviews", filters=[
            [("observation_id_a", "==", target_id)], [("observation_id_b", "==", target_id)]])
        return tables

    def raster_ancestry(self, raster_id):
        """One row per ancestor edge, including a root row for each terminal raster."""
        edges = self.read("lineage_roles")
        todo, seen, records = [raster_id], set(), []
        grouped = edges.groupby("child_raster_id").indices
        while todo:
            k = todo.pop()
            if k in seen:
                continue
            seen.add(k)
            links = edges.iloc[grouped.get(k, [])]
            todo.extend(links.parent_raster_id)
            records.extend(links.to_dict("records") or [dict(child_raster_id=k)])
        assets = self.read("rasters", filters=[("raster_id", "in", sorted(seen))])
        require(len(assets) == len(seen), "Unknown raster or orphan parent")
        details = self.read("raster_assets", filters=[("raster_id", "in", sorted(seen))])
        frame = pd.DataFrame(records, columns=edges.columns).rename(columns={"child_raster_id": "raster_id"})
        return frame.merge(assets, on="raster_id").merge(details, on="raster_id", suffixes=("_link", ""))

    def unresolved_associations(self):
        return self.read("pair_reviews", filters=[[("identity_status", "==", "unresolved")],
            [("temporal_disposition", "in", ["candidate_review", "component_review_required"])]])

    def identity_conflicts(self):
        components = self.read("components", filters=[("status", "in", ["contradictory", "historical_review"])])
        return self.read("component_members", ["vessel_id", "component_id"]).merge(components, on="component_id")
