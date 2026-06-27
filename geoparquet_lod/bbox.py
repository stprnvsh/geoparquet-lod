"""Bbox covering column (format §8 item 4, writer §W4.4).

A GeoParquet 1.1 ``covering`` struct column (xmin, ymin, xmax, ymax) over the primary
geometry, in ``canonical_crs``.  This is what lets generic Parquet engines prune by
bounding box (raw WKB yields no useful column statistics), and it is the per-row
spatial substrate the ``rtree_scale`` index leaves equal (§7.6).
"""
from __future__ import annotations

import numpy as np
import pyarrow as pa
import shapely


def compute_bounds(geoms: np.ndarray) -> np.ndarray:
    """(N, 4) float64 array of [xmin, ymin, xmax, ymax] in input CRS order."""
    return shapely.bounds(geoms)


def covering_struct_array(bounds: np.ndarray, bbox_column: str) -> pa.Array:
    """Build the pyarrow struct array for the covering column."""
    return pa.StructArray.from_arrays(
        [
            pa.array(bounds[:, 0], type=pa.float64()),
            pa.array(bounds[:, 1], type=pa.float64()),
            pa.array(bounds[:, 2], type=pa.float64()),
            pa.array(bounds[:, 3], type=pa.float64()),
        ],
        names=["xmin", "ymin", "xmax", "ymax"],
    )


def covering_metadata(bbox_column: str) -> dict:
    """The GeoParquet 1.1 ``covering`` metadata block for the primary column."""
    return {
        "bbox": {
            "xmin": [bbox_column, "xmin"],
            "ymin": [bbox_column, "ymin"],
            "xmax": [bbox_column, "xmax"],
            "ymax": [bbox_column, "ymax"],
        }
    }
