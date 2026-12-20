"""Local-only aggregate review of the vessel extension. No donor or membership application."""
from pathlib import Path
import sys
import tempfile
import time
import pandas as pd

from . import acquisition as acq, vtor_vessel as vv
from . import vtor_queries
from .pipeline import sha256_file
from .split_exports import digest, read_json, verify_manifest, write_json, require
from .vtor_queries import Catalog

SCHEMA = "opensarship-vtor-vessel-review-v1"


def build_report(root, directory, parents):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    catalog = Catalog(directory, parents)
    identity = dict(schema=SCHEMA, product=sha256_file(directory/"manifest.json"),
                    generator=sha256_file(Path(__file__)), queries=sha256_file(Path(vtor_queries.__file__)),
                    pandas=pd.__version__, matplotlib=matplotlib.__version__)
    parent = acq.filesystem_path(Path(root).resolve()/"reports/vtor_vessel"/vv.VERSION)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent/digest(identity)
    if dest.exists():
        verify_manifest(dest, SCHEMA)
        return dest
    summary = read_json(directory/"summary.json")
    structural = read_json(parents.structural/"manifest.json")["counts"]
    graph = read_json(parents.graph/"manifest.json")["counts"]
    counts = read_json(directory/"manifest.json")["counts"]
    targets = catalog.targets(scope="candidate")
    require(targets.target_id.is_unique and len(targets) == structural["observations"], "Target conservation failed")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".stage-") as tmp:
        stage = Path(tmp)/dest.name
        stage.mkdir()

        def save(name, df):
            df.to_csv(stage/(name+".csv"), index=False)
            return df

        def group(name, df, fields):
            return save(name, df.groupby(fields, dropna=False).size().rename("count").reset_index())

        def bars(ax, series, title):
            if series.empty:
                ax.text(.5, .5, "No comparable records", ha="center", transform=ax.transAxes)
            else:
                series = series.sort_values()
                b = ax.barh(series.index.astype(str), series, color="#247582")
                ax.bar_label(b, padding=3, fmt="%d")
                ax.margins(x=.23)
            ax.set_title(title)
            ax.spines[["top", "right"]].set_visible(False)

        def figure(fig, name):
            fig.savefig(stage/(name+".png"), dpi=150)
            plt.close(fig)

        check = [
            ("product targets", structural["observations"], len(targets)),
            ("source occurrences", structural["source_records"], targets.xml_record_id.nunique()),
            ("event candidates", structural["vessel_times"], targets.event_id.nunique()),
            ("encounters", structural["vessel_times"], counts["encounters"]),
            ("vessel candidates", structural["vessels"], targets.vessel_id.nunique()),
            ("patches", structural["observations"], counts["patches"]),
            ("raster assets", structural["rasters"], counts["raster_assets"]),
            ("raster parent links", structural["raster_lineage"], counts["lineage_roles"]),
            ("attempts", structural["raster_attempts"], summary["withheld_or_completed_attempts"]),
            ("eligibility", structural["observations"]+structural["rasters"], structural["eligibility"]),
            ("nodes", graph["nodes"]+counts["nodes"], summary["graph_nodes"]),
            ("edges", graph["edges"]+counts["edges"], summary["graph_edges"])]
        require(all(a == b for _, a, b in check), "Vessel population accounting failed")
        save("population_conservation", pd.DataFrame(check, columns=["population", "expected", "observed"]))
        group("omissions", targets, ["product_type", "omitted"])
        events = targets.groupby("event_id").product_type.agg(lambda s: "+".join(sorted(set(s))))
        save("event_overlap", events.value_counts().rename_axis("products").reset_index(name="events"))
        # Retain the distinction between coincident AIS messages and separate
        # product-specific measurements in the same candidate event.
        pair_metrics = ["sar_dt_s", "ais_dt_s", "sar_distance_m", "ais_distance_m", "projected_distance_m"]
        same = catalog.read("identity_pairs", ["observation_id_a", "observation_id_b", *pair_metrics],
                            filters=[("same_time", "==", True)])
        products = targets.set_index("target_id").product_type
        a = same.observation_id_a.map(products)
        b = same.observation_id_b.map(products)
        same["products"] = (a+"+"+b).where(a <= b, b+"+"+a)
        stats = (same.melt(id_vars="products", value_vars=pair_metrics).groupby(
            ["products", "variable"]).value.describe(percentiles=[.05, .5, .95]).reset_index()
            if len(same) else pd.DataFrame(columns=["products", "variable", "count", "mean", "std",
                                                    "min", "5%", "50%", "95%", "max"]))
        save("event_pair_residuals", stats)
        group("component_review", catalog.read("components"), ["status", "repeated_scene",
                                                                "simultaneous_position_difference"])
        pairs = catalog.read("pair_reviews", ["identity_status", "temporal_disposition", "temporal_status"])
        group("association_review", pairs, ["identity_status", "temporal_status", "temporal_disposition"])
        fig, axes = plt.subplots(1, 2, figsize=(12, 4), constrained_layout=True)
        bars(axes[0], events.value_counts(), "Products per candidate event")
        bars(axes[1], pairs.temporal_disposition.value_counts(), "Pair dispositions")
        figure(fig, "events_and_review")

        # Signed offsets use the same order for all products. Keep separate denominators.
        m = catalog.read("sar_ais_matches").merge(
            catalog.read("position_residuals", ["observation_id", "original_to_sar_m", "projected_to_sar_m",
                         "dynamic_payload_sha256", "dynamic_payload_complete"]), on="observation_id", validate="1:1")
        m = m.merge(targets, left_on="observation_id", right_on="target_id", validate="1:1")
        metrics = ["ais_minus_sar_s", "original_to_sar_m", "projected_to_sar_m", "distance_error_m",
                   "length_error_m", "length_error_rate"]
        long = m.melt(id_vars="product_type", value_vars=metrics)
        save("residuals", long.groupby(["product_type", "variable"]).value.describe(
            percentiles=[.05, .5, .95]).reset_index())
        complete = m.loc[m.dynamic_payload_complete.eq(True)]
        multiplicity = complete.groupby("dynamic_payload_sha256").size()
        save("source_dependence", multiplicity.value_counts().rename_axis("occurrences").reset_index(name="payloads"))
        group("payload_coverage", m, ["product_type", "dynamic_payload_complete"])
        ann = catalog.read("sar_annotations", ["observation_id", "manual_length_m"])
        attrs = catalog.read("vessel_attributes", ["observation_id", "field", "numeric_value", "normalization_status"])
        group("attribute_missingness", attrs, ["field", "normalization_status"])
        fields = ["ais_length_m", "ais_width_m", "mt_length_overall_m", "mt_width_extreme_m"]
        wide = attrs[attrs.field.isin(fields)].pivot(index="observation_id", columns="field", values="numeric_value")
        lengths = targets.join(ann.set_index("observation_id"), on="target_id").join(wide, on="target_id")
        diffs = []
        for f in ["manual_length_m", *fields]:
            groups = lengths.groupby("event_id")[f]
            spread = (groups.max()-groups.min()).where(groups.count() >= 2).dropna()
            diffs.append((f, len(spread), int(spread.gt(0).sum()), spread.median() if len(spread) else None))
        conflicts = save("measurement_disagreement", pd.DataFrame(diffs, columns=[
            "field", "events_with_multiple_values", "unequal_events", "median_range_m"]))
        fig, axes = plt.subplots(2, 2, figsize=(12, 8), constrained_layout=True)
        for ax, f, label in zip(axes[0], metrics[:2], ["AIS minus SAR (s)", "Reported AIS to SAR center (m)"]):
            for product, data in m.groupby("product_type"):
                series = data[f].dropna().sort_values()
                if len(series):
                    ax.step(series, (pd.RangeIndex(len(series))+1)/len(series), label=product, where="post")
            if ax.lines:
                ax.legend()
            ax.set(xlabel=label, ylabel="Cumulative fraction", ylim=(0, 1.02))
        bars(axes[1, 0], conflicts.set_index("field").unequal_events, "Events with unequal recorded values")
        bars(axes[1, 1], multiplicity.value_counts(), "Complete AIS payloads by occurrence count")
        figure(fig, "measurement_evidence")

        patches = catalog.read("patches")
        group("patch_quality", patches, ["bounds_status", "negative_bounds", "reordered", "noise_block",
                                        "interference_status", "interference", "multi_ship_status", "multi_ship", "port_status", "port"])
        group("product_mapping", catalog.read("product_details"), ["xml_status", "xml_count"])
        group("channel_mapping", catalog.read("raster_bands", ["mapping_status"]), ["mapping_status"])
        group("attempts", catalog.read("raster_attempts", ["kind", "status", "reason"]), ["kind", "status", "reason"])
        assets = catalog.read("raster_assets", ["frame", "registration", "source_link", "footprint", "storage_format", "dtype"])
        group("lineage_coverage", assets, list(assets.columns))
        fig, axes = plt.subplots(1, 2, figsize=(13, 4), constrained_layout=True)
        bars(axes[0], patches.interference_status.value_counts(), "Interference evidence availability")
        bars(axes[1], assets.registration.value_counts(), "Raster registration coverage")
        figure(fig, "patch_and_lineage")
        write_json(stage/"summary.json", summary)
        write_json(stage/"manifest.json", dict(schema=SCHEMA, identity=identity, identity_sha256=dest.name,
                    files={p.name: sha256_file(p) for p in sorted(stage.iterdir())}))
        verify_manifest(stage, SCHEMA)
        acq.publish_directory(stage, dest)
    return dest


def peak_memory_bytes():
    """Local process lifetime peak, where the operating system exposes one."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize",
                     "PeakPaged", "Paged", "PeakNonPaged", "NonPaged", "Pagefile", "PeakPagefile")]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            handle = ctypes.windll.kernel32.GetCurrentProcess
            handle.restype = wintypes.HANDLE
            if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(handle()), ctypes.byref(c), c.cb):
                return c.PeakWorkingSetSize
            return None
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    except (OSError, ImportError, AttributeError):
        return None


def validate(root, enhancement_version):
    start = time.perf_counter()
    parents = vv.resolve(root, enhancement_version)
    directory = vv.build(root, parents)
    reload_start = time.perf_counter()
    graph = vv.load_graph(directory, parents, check=True)
    elapsed = time.perf_counter()-reload_start
    del graph
    report = build_report(root, directory, parents)
    s = read_json(directory/"summary.json")
    print(f"Vessel product\n\n{directory}\n\nScientific review\n\n{report}\n", flush=True)
    return {"metrics": {"vtor_vessel_"+k: v for k, v in s.items()},
            "digests": {"vtor_vessel_manifest": sha256_file(directory/"manifest.json"),
                        "vtor_vessel_review_manifest": sha256_file(report/"manifest.json")},
            "local": dict(directory=str(directory), report_directory=str(report),
                          runtime_seconds=time.perf_counter()-start, reload_and_check_seconds=elapsed,
                          peak_process_bytes=peak_memory_bytes())}
