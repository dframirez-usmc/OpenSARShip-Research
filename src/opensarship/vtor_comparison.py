"""Bounded comparison shared by the unsplit input and independent rebuild checks."""
from itertools import zip_longest

import pyarrow.parquet as pq

from .split_exports import require


def compare(left, right, name):
    """Compare decoded values including ordered nested evidence, even across Parquet writers."""
    with pq.ParquetFile(left) as a, pq.ParquetFile(right) as b:
        require(a.schema_arrow == b.schema_arrow and a.metadata.num_rows == b.metadata.num_rows,
                "Schema or population mismatch in "+name)
        for i, (x, y) in enumerate(zip_longest(a.iter_batches(256), b.iter_batches(256))):
            require(x is not None and y is not None, "Batch coverage mismatch in "+name)
            if not x.equals(y):
                fields = [k for k in a.schema_arrow.names if not x.column(k).equals(y.column(k))]
                raise ValueError(f"Value mismatch in {name}, batch {i}, fields {fields}")
        return a.metadata.num_rows
