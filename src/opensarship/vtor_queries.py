"""Notebook queries with explicit scope and source identifiers."""
from pathlib import Path
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import vtor, vtor_graph as vg, vtor_identity as vi, vtor_vessel as vessel, vtor_associations as ledger
from .split_exports import require


class Catalog:
    def __init__(self, directory, parents):
        self.directory, self.parents = Path(directory), parents
        vessel.check_inputs(self.directory, parents)

    def read(self, table, columns=None, filters=None):
        # Both discovery passes have a blocking audit. Both graph layers have topology.
        if "." in table:
            layer, table = table.split(".", 1)
            path, specs = {"structural": (self.parents.structural, vtor.SPECS),
                           "identity": (self.parents.identity, vi.SPECS),
                           "graph": (self.parents.graph, vg.SPECS),
                           "vessel": (self.directory, vessel.SPECS)}[layer]
            require(table in specs, "Unknown relation")
        elif table in vessel.SPECS:
            path = self.directory
        elif table in vtor.SPECS:
            path = self.parents.structural
        elif table in vg.SPECS:
            path = self.parents.graph
        elif table in vi.SPECS:
            path = self.parents.identity
        else:
            raise KeyError(table)
        return pd.read_parquet(path/(table+".parquet"), columns=columns, filters=filters)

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
