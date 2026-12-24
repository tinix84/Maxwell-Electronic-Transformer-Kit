# --------------------------------------------------------------------------
# Derived from the "Electronic Transformer Kit" (ANSYS Maxwell R16.1-2015.1).
# Copyright (c) 2015 by ANSYS Inc.  All rights reserved.
#
# This source file may be used and distributed without restriction
# provided that this copyright statement is not removed from the file
# and that any derivative work contains this copyright notice.
#
# ANSYS Incorporation makes no warranty of any kind with regard to the
# use of this Software, either expressed or implied, including, but not
# limited to the fitness for a particular purpose.
#
# This derivative work is not made, reviewed or endorsed by ANSYS.
# --------------------------------------------------------------------------
"""Minimal reader for the .vtu files that Elmer writes (raw appended data)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

_TYPES = {"Float64": "<f8", "Float32": "<f4", "Int32": "<i4", "Int64": "<i8", "UInt8": "<u1", "Int8": "<i1"}


@dataclass
class ElementFields:
    """Tetrahedra only.  Point data is per element and corner: shape (n, 4, ...)."""

    points: np.ndarray  # (n, 4, 3), metres
    body: np.ndarray  # (n,)
    data: dict[str, np.ndarray]


def arrays(path) -> dict[str, np.ndarray]:
    """All data arrays of the file by their lower-case name."""
    raw = open(path, "rb").read()
    split = raw.index(b"<AppendedData")
    start = raw.index(b"_", split) + 1
    header = raw[:split].decode("ascii", "replace")
    out = {}
    for tag in re.findall(r"<DataArray[^>]*>", header):
        a = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        at = start + int(a["offset"])
        size = int(np.frombuffer(raw, "<u4", 1, at)[0])
        dtype = np.dtype(_TYPES[a["type"]])
        values = np.frombuffer(raw, dtype, size // dtype.itemsize, at + 4)
        n = int(a.get("NumberOfComponents", 1))
        out[a.get("Name", "points").lower()] = values.reshape(-1, n) if n > 1 else values
    return out


def read(path) -> ElementFields:
    a = arrays(path)
    is_tet = a["types"] == 10
    ends = a["offsets"][is_tet]
    corner = a["connectivity"][ends[:, None] - np.arange(4, 0, -1)]
    skip = {"types", "offsets", "connectivity", "geometryids", "points"}
    data = {k: v[corner] for k, v in a.items() if k not in skip}
    return ElementFields(a["points"][corner], a["geometryids"][is_tet], data)


def tet_volumes(points: np.ndarray) -> np.ndarray:
    e = points[:, 1:] - points[:, :1]
    return np.abs(np.linalg.det(e)) / 6
