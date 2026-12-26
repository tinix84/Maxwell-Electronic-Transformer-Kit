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
"""Ferrite core loss with the kit's Steinmetz data: p = cm * f^x * B^y."""

from __future__ import annotations

import math

import numpy as np

from ..library import CoreMaterial
from .mesh import MeshInfo
from .post import Solution, superpose

LINEAR_LIMIT = 0.3  # T; power ferrites saturate a little above this at 100 degC


def core_flux_density(m: Solution, mesh: MeshInfo, turn_currents) -> tuple[np.ndarray, np.ndarray]:
    """(|B| amplitude, volume) of the core elements for given peak turn currents."""
    b, _ = superpose(m, turn_currents)
    core = m.fields.body == mesh.core
    amplitude = np.sqrt((np.abs(b[core]) ** 2).sum(axis=1))
    return amplitude, m.fields.volume[core]


def core_loss(m: Solution, mesh: MeshInfo, material: CoreMaterial, turn_currents) -> dict[str, float]:
    """Loss in W of the complete core, for sinusoidal flux without DC bias."""
    if material.cm is None:
        raise ValueError(f"the kit has no loss data for {material.name}")
    b, v = core_flux_density(m, mesh, turn_currents)
    p = material.cm * m.frequency**material.x * b**material.y
    volume = mesh.sectors * v.sum()
    return {
        "loss_W": float(mesh.sectors * (p * v).sum()),
        "B_rms_volume_T": float(math.sqrt((b**2 * v).sum() / v.sum())),
        "B_max_T": float(b.max()),
        "core_volume_mm3": float(volume * 1e9),
    }
