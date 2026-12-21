"""Headless, editable publication figures from independently audited tables."""
from pathlib import Path
import math


def render(directory, tables):
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    import numpy as np

    # No GUI or workstation display is required. Fixed SVG IDs and stripped
    # timestamps improve repeatability within the same plotting environment.
    plt.switch_backend("Agg")
    colors = {"train":"#22577A", "test":"#D17A22", "all":"#4B6173"}
    directory = Path(directory)
    def save(fig, name):
        fig.savefig(directory/(name+".svg"), bbox_inches="tight", metadata={"Date":None})
        fig.savefig(directory/(name+".png"), dpi=300, bbox_inches="tight", metadata={"Software":"OpenSARShip-Research"})
        plt.close(fig)
    def nice(field):
        return field.replace("marinetraffic", "MT").replace("derived_", "").replace("taxonomy_", "").replace("_", " ")
    with mpl.rc_context({"font.size":10, "axes.spines.top":False, "axes.spines.right":False,
                         "axes.grid":True, "grid.alpha":.22, "axes.axisbelow":True,
                         "svg.hashsalt":"opensarship-benchmark", "svg.fonttype":"none", "font.family":"DejaVu Sans"}):
        fields = sorted({r["field"] for r in tables["task_statistics"]})
        task = {(r["field"], r["partition"]):r for r in tables["task_statistics"]}
        y = np.arange(len(fields))
        fig, axes = plt.subplots(1, 2, figsize=(12, max(4, len(fields)*.33+1.4)), sharey=True, layout="constrained")
        for ax, metric, title in zip(axes, ("observations", "samples"), ("Observation support", "VQA sample support")):
            for split, offset in (("train",-.18),("test",.18)):
                ax.barh(y+offset, [task.get((f,split),{}).get(metric,0) for f in fields], height=.34, label=split.upper(), color=colors[split])
            ax.set_title(title); ax.set_xlabel(metric.capitalize()); ax.ticklabel_format(axis="x",style="plain")
        axes[0].set_yticks(y, [nice(f) for f in fields]); axes[0].invert_yaxis(); axes[1].legend(frameon=False)
        save(fig,"figure_task_support")

        classes = tables["class_coverage"]
        if classes:
            fields = sorted({r["source_field"] for r in classes}); y = np.arange(len(fields))
            statuses = [("both", "Both partitions", "#24786D"), ("single_protected_group", "Single protected group", "#D17A22"),
                        ("train_only_group_constraint", "Other group constraint", "#8A8F99")]
            fig, ax = plt.subplots(figsize=(8, max(3,len(fields)*.6+1.4)), layout="constrained")
            left = np.zeros(len(fields))
            for status, title, color in statuses:
                counts = np.array([sum(r["source_field"]==f and r["status"]==status for r in classes) for f in fields])
                ax.barh(y, counts, left=left, label=title, color=color)
                for i,n in enumerate(counts):
                    if n: ax.text(left[i]+n/2, i, str(n), ha="center", va="center", color="white", weight="bold", fontsize=9)
                left += counts
            ax.set_yticks(y,[nice(f) for f in fields]); ax.invert_yaxis(); ax.set_xlabel("Emitted classes"); ax.set_title("Categorical coverage under leakage protection")
            ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(.5,-.18), ncol=2)
            save(fig,"figure_class_coverage")

        groups = tables["group_sizes"]
        fig, ax = plt.subplots(figsize=(7,4), layout="constrained")
        ax.bar([r["observations"] for r in groups],[r["groups"] for r in groups], color=colors["all"])
        ax.set(xlabel="VQA-bearing observations per protected group", ylabel="Number of groups (log scale)", yscale="log",
               title="Protected group size distribution")
        save(fig,"figure_protected_groups")

        numeric = tables["numeric_histograms"]
        if numeric:
            fields = sorted({r["field"] for r in numeric}); nrows = math.ceil(len(fields)/3)
            fig, axes = plt.subplots(nrows,3,figsize=(13,3*nrows),squeeze=False,layout="constrained")
            units = {r["field"]:r["unit"] for r in tables["numeric_statistics"]}
            for ax, field in zip(axes.flat,fields):
                for split in ("train","test"):
                    rows = [r for r in numeric if r["field"]==field and r["partition"]==split]
                    ax.stairs([r["fraction"] for r in rows],[rows[0]["left"]]+[r["right"] for r in rows],
                              color=colors[split],label=split.upper(),linewidth=1.6)
                ax.set_title(nice(field),fontsize=10); ax.set_xlabel(units[field] or "Ratio")
                ax.set_ylabel("Fraction per bin")
            axes.flat[0].legend(frameon=False)
            for ax in list(axes.flat)[len(fields):]: ax.set_visible(False)
            fig.suptitle("Quantitative distributions by partition (common ALL bins)")
            save(fig,"figure_numeric_distributions")

        provenance = tables["provenance"]
        if provenance:
            fields = sorted({r["field"] for r in provenance}); kinds = sorted({r["provenance"] for r in provenance})
            fig, axes = plt.subplots(1,2,figsize=(12,max(4,len(fields)*.32+2)),sharey=True,layout="constrained")
            palette = mpl.colormaps["tab20"]
            y = np.arange(len(fields))
            for split, ax in zip(("train","test"),axes):
                left = np.zeros(len(fields))
                for i,kind in enumerate(kinds):
                    ns = np.array([sum(r["samples"] for r in provenance if r["field"]==f and r["partition"]==split and r["provenance"]==kind)/
                                   max(1,sum(r["samples"] for r in provenance if r["field"]==f and r["partition"]==split)) for f in fields])
                    ax.barh(y, ns, left=left, color=palette(i%20), label=kind.replace("_"," ")); left += ns
                ax.set(xlim=(0,1),xlabel="Fraction of emitted samples",title=split.upper())
            axes[0].set_yticks(y,[nice(f) for f in fields]); axes[0].invert_yaxis()
            axes[0].legend(frameon=False,loc="upper left",bbox_to_anchor=(0,-.12),fontsize=8,ncol=2)
            fig.suptitle("Answer provenance composition by task")
            save(fig,"figure_answer_provenance")
