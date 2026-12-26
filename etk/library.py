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
"""Configuration shared by both solvers: the .tab tables in CoreUDM.

They stay in that folder because Maxwell needs it complete in its library.
"""

from __future__ import annotations

import functools
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

def data_dir() -> Path:
    """Folder that holds CoreData.tab: $ETK_DATA_DIR, or CoreUDM of this repository."""
    env = os.environ.get("ETK_DATA_DIR")
    candidates = [Path(env)] if env else [p / "CoreUDM" for p in Path(__file__).resolve().parents]
    for c in candidates:
        if (c / "CoreData.tab").is_file():
            return c
    raise FileNotFoundError(
        "CoreData.tab not found. Keep the 'etk' folder inside the kit's repository, "
        "or set ETK_DATA_DIR to its CoreUDM folder."
    )


def _rows(name: str) -> list[list[str]]:
    """Fields of a tab-separated table, without comments and empty lines."""
    out = []
    for line in (data_dir() / name).read_text(encoding="utf-8", errors="replace").splitlines():
        fields = [f.strip() for f in line.split("%")[0].split("\t") if f.strip()]
        if fields:
            out.append(fields)
    return out


@functools.cache
def settings() -> dict[str, dict[str, float]]:
    """CommonSettings.tab as {group: {name: value}}."""
    out: dict = {}
    for group, name, value in _rows("CommonSettings.tab"):
        out.setdefault(group, {})[name] = float(value)
    return out


def core_dim_count() -> dict[str, int]:
    """Number of data sheet dimensions that each core shape uses."""
    return {k: int(v) for k, v in settings()["CoreDimensions"].items()}


def region_padding() -> float:
    """Air around the model on each side, as a fraction of its size."""
    return settings()["Model"]["RegionPaddingPercent"] / 100


def mesh_length(design) -> float:
    """The kit's element size limit for core and coil, mm."""
    return max(abs(x) for x in design.dims) / settings()["Model"]["MeshLengthDivisor"]


def load_cores() -> dict[str, dict[str, dict[str, list[float]]]]:
    """{supplier: {core type: {model: [D1, D2, ...]}}}, in mm."""
    cores: dict = {}
    counts = core_dim_count()
    for supplier, kind, model, *dims in _rows("CoreData.tab")[1:]:
        n = counts[kind]
        if len(dims) < n:
            raise ValueError(f"CoreData.tab: {supplier} {model} has {len(dims)} dimensions, expected {n}")
        cores.setdefault(supplier, {}).setdefault(kind, {})[model] = [float(x) for x in dims[:n]]
    return cores


@dataclass
class CoreMaterial:
    name: str
    frequency: np.ndarray  # Hz
    mu_r: np.ndarray
    # Steinmetz: p [W/m3] = cm * f[Hz]**x * B[T]**y.  None if the kit has no data.
    cm: float | None = None
    x: float | None = None
    y: float | None = None
    density: float | None = None
    conductivity: float | None = None

    def mu(self, f: float) -> float:
        """Relative permeability, piecewise linear in frequency as in the kit."""
        return float(np.interp(f, self.frequency, self.mu_r))


def core_materials() -> list[str]:
    return sorted(p.stem for p in (data_dir() / "MaterialData").glob("*.tab") if p.stem != "matdata")


def load_core_material(name: str) -> CoreMaterial:
    folder = data_dir() / "MaterialData"
    path = folder / f"{name}.tab"
    if name not in core_materials():
        raise ValueError(f"core material '{name}' is not in the library: {', '.join(core_materials())}")
    pts = []
    for row in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            f, mu = (float(v) for v in row.split("\t")[:2])
        except ValueError:
            continue  # header or blank line
        pts.append((f, mu))
    pts = np.array(sorted(pts))
    mat = CoreMaterial(name, pts[:, 0], pts[:, 1])
    for row in (folder / "matdata.tab").read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
        f = row.split("\t")
        if f[0].strip() == name:
            mat.conductivity, mat.cm, mat.x, mat.y, mat.density = (float(v) for v in f[1:6])
    return mat


def coil_conductivity(name: str) -> float:
    """S/m"""
    metals = settings()["CoilConductivity"]
    if name not in metals:
        raise ValueError(f"coil material must be one of {', '.join(metals)}")
    return metals[name]
