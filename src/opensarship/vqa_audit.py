"""Diagnostics for image-frame assumptions and actual serialized metadata sparsity."""
from collections import defaultdict
import math
from statistics import median
from pathlib import Path
from .split_exports import require


def circular_error(a,b):
    return abs((a-b+180)%360-180)


def orientation_audit(frame):
    """Evaluate competing rotation signs on nominally square GRD rasters.

    Agreement is diagnostic only: neither sign is automatically adopted.
    Course is not bow direction; the manual annotation is not independent GT.
    Counts are per observation rather than per polarization or VQA sample.
    """
    from .vqa import finite, bow_orientation
    groups=defaultdict(lambda: {"observations":0,"north_available":0,"manual_available":0,
                                 "heading_available":0,"course_available":0,
                                 "plus_errors":[],"minus_errors":[]})
    for row in frame.to_dict("records"):
        product=row.get("product_type")
        if product not in ("GRD","SLC"):
            from .products import parse_sentinel1_product
            product=parse_sentinel1_product(row["scene_id"]).get("product_type","unknown")
        group=groups[product]
        north=finite(row.get("sar_north_direction_deg"))
        heading=finite(row.get("ais_true_heading_deg"))
        course=finite(row.get("ais_course_over_ground_deg"))
        manual=bow_orientation(row)
        r,a=finite(row.get("range_pixel_spacing_m")),finite(row.get("azimuth_pixel_spacing_m"))
        group["observations"]+=1
        for key,v in (("north_available",north),("manual_available",manual),("heading_available",heading),("course_available",course)):
            group[key]+=int(v is not None)
        if (product=="GRD" and r and a and r>0 and a>0 and math.isclose(r,a,rel_tol=.01)
                and north is not None and 0<=north<=360 and heading is not None and 0<=heading<360 and manual is not None):
            group["plus_errors"].append(circular_error(heading+north,manual))
            group["minus_errors"].append(circular_error(heading-north,manual))
    result={}
    for product,g in groups.items():
        plus,minus=g.pop("plus_errors"),g.pop("minus_errors")
        result[product]={**g,"square_grd_comparisons":len(plus),
                         "plus_median_circular_error_deg":median(plus) if plus else None,
                         "minus_median_circular_error_deg":median(minus) if minus else None}
    return result


def metadata_audit(stage,splits,schema):
    """Count actual nulls at sample level; distinguish fields from missing targets."""
    import pyarrow.parquet as pq
    result={}
    for split in splits:
        p=pq.ParquetFile(Path(stage)/(split+".parquet"))
        counts={f"{parent}.{f.name}":{"non_null":0,"null":0}
                for parent in ("image","collection_metadata") for f in schema.field(parent).type}
        counts["short_label_numeric"]={"non_null":0,"null":0}
        for batch in p.iter_batches(columns=["image","collection_metadata","short_label_numeric"],batch_size=8192):
            for parent in ("image","collection_metadata"):
                arr=batch.column(batch.schema.get_field_index(parent))
                require(arr.null_count==0,"Missing metadata struct")
                for field in arr.type:
                    values=arr.field(field.name)
                    c=counts[f"{parent}.{field.name}"]
                    c["null"]+=values.null_count
                    c["non_null"]+=len(values)-values.null_count
            arr=batch.column(batch.schema.get_field_index("short_label_numeric"))
            counts["short_label_numeric"]["null"]+=arr.null_count
            counts["short_label_numeric"]["non_null"]+=len(arr)-arr.null_count
        require(all(c["null"]+c["non_null"]==p.metadata.num_rows for c in counts.values()),"Metadata null accounting mismatch")
        result[split]=counts
    return result


def prune_all_null(stage,splits,schema,report):
    """Drop only globally all-null optional struct members, preserving required keys.

    Arrow nulls compress efficiently; this is schema cleanup, not imputing values.
    Project all rows and independently compare the rewritten table batches.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    required={"image.path","image.image_id","image.sha256","image.representation","image.format",
              "image.native_dtype","image.array_dtype","image.native_axes","image.native_shape_json",
              "image.layout_status","image.width_px","image.height_px","image.channel_count",
              "image.complex","image.polarization","image.product_type",
              "collection_metadata.scene_id","collection_metadata.satellite","collection_metadata.acquisition_mode",
              "collection_metadata.acquisition_mode_description","collection_metadata.product_type",
              "collection_metadata.product_code","collection_metadata.plane","collection_metadata.polarization",
              "collection_metadata.product_polarizations","collection_metadata.polarization_band_order_verified"}
    if not any(c["non_null"] for s in report.values() for c in s.values()):
        return []
    removed=sorted(k for k in next(iter(report.values())) if "." in k and k not in required
                   and all(s[k]["non_null"]==0 for s in report.values()))
    if not removed:
        return []
    parents=("image","collection_metadata")
    new=pa.schema([pa.field(f.name,pa.struct([child for child in f.type if f"{f.name}.{child.name}" not in removed]))
                   if f.name in parents else f for f in schema])
    def project(batch):
        arrays=[]
        for field in new:
            array=batch.column(batch.schema.get_field_index(field.name))
            if field.name in parents:
                array=pa.StructArray.from_arrays([array.field(c.name) for c in field.type],fields=list(field.type))
            arrays.append(array)
        return pa.RecordBatch.from_arrays(arrays,schema=new)
    for split in splits:
        path=Path(stage)/(split+".parquet")
        tmp=path.with_name(split+".projected.parquet")
        with pq.ParquetWriter(tmp,new,compression="zstd") as writer:
            for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
                writer.write_batch(project(batch))
        old=pq.ParquetFile(path)
        updated=pq.ParquetFile(tmp)
        require(old.metadata.num_rows==updated.metadata.num_rows,"Pruned row count mismatch")
        from itertools import zip_longest
        for left,right in zip_longest(old.iter_batches(batch_size=4096),updated.iter_batches(batch_size=4096)):
            require(left is not None and right is not None and project(left).equals(right),"Pruned metadata round-trip differs")
        # Explicitly close Arrow handles before replacing on Windows.
        old.close();updated.close()
        tmp.replace(path)
    return removed
