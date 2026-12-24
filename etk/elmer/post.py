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
"""From element fields to turn-level impedance matrices.

Notation: solution n has 1 V on turn n and 0 V on all other turns.

Magnetostatic: I_n = int J_n.E_n / 1 V and L_mn = int nu B_m.B_n / (I_m I_n).
Harmonic: for two solutions of the same system the power theorem gives
    Y_mn = int J_m.J_n / sigma + j w int nu B_m.B_n      (no conjugation),
and Z = Y^-1.  The same current follows directly from I_m = int J_n.E0_m, where
E0_m is the static unit-voltage field of turn m.  Both must agree.

Integrals run over the symmetry sector.  A complete turn is made of
``sectors`` equal parts in series, hence the factor on L and Z.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..circuit import TurnMatrix
from . import vtu
from .cores import MIRRORS
from .mesh import MeshInfo

MU0 = 4e-7 * math.pi
_MASS = (np.ones((4, 4)) + np.eye(4)) / 20  # int N_i N_j / volume on a tetrahedron


@dataclass
class Fields:
    """Element data of the sector, with one unit solution per turn."""

    points: np.ndarray  # (elements, 4, 3), m
    body: np.ndarray
    volume: np.ndarray  # m3
    b: np.ndarray  # (turns, elements, 3): T per ampere in turn n, all others open
    j: np.ndarray  # (turns, conductor elements, corners, 3): A/m2 per ampere; 1 corner if constant
    conductor: np.ndarray  # mask of the conductor elements


@dataclass
class Solution(TurnMatrix):
    """Turn matrix together with the fields it comes from."""

    fields: Fields | None = None
    check: float = 0.0  # relative mismatch of the two current evaluations
    unit_e: np.ndarray | None = field(default=None, repr=False)  # static only


def _geometry(mesh: MeshInfo, first: vtu.ElementFields, mu_r: float):
    volume = vtu.tet_volumes(first.points)
    nu = np.where(first.body == mesh.core, 1 / (mu_r * MU0), 1 / MU0)
    conductor = np.isin(first.body, [t.body for t in mesh.turns])
    return volume, nu, conductor


def static(files, mesh: MeshInfo, mu_r: float, sigma: float) -> Solution:
    first = vtu.read(files[0])
    volume, nu, cond = _geometry(mesh, first, mu_r)
    b, j = [], []
    for f in files:
        d = vtu.read(f).data
        b.append(d["magnetic flux density e"].mean(axis=1))
        j.append(d["current density e"].mean(axis=1)[cond])
    b, j = np.array(b), np.array(j)
    joule = np.einsum("mei,nei,e->mn", j, j, volume[cond] / sigma, optimize=True)
    current = np.diag(joule).copy()  # at 1 V
    off = joule - np.diag(current)
    check = float(abs(off).max() / current.max())
    x = (b * np.sqrt(volume * nu)[None, :, None]).reshape(len(files), -1)
    s = mesh.sectors
    inductance = s * (x @ x.T) / np.outer(current, current)
    unit = Fields(first.points, first.body, volume,
                  b / current[:, None, None], (j / current[:, None, None])[:, :, None], cond)
    return Solution(0.0, np.diag(s / current), inductance, unit, check, unit_e=j / sigma)


def harmonic(files, mesh: MeshInfo, mu_r: float, sigma: float, frequency: float, dc: Solution) -> Solution:
    first = vtu.read(files[0])
    if first.points.shape != dc.fields.points.shape or not np.allclose(first.points, dc.fields.points):
        raise ValueError("the static and the harmonic run must use the same mesh")
    volume, nu, cond = _geometry(mesh, first, mu_r)
    n, w = len(files), 2 * math.pi * frequency
    root = np.linalg.cholesky(_MASS).T
    b, j, xj = [], [], []
    for f in files:
        d = vtu.read(f).data
        b.append((d["magnetic flux density re e"] + 1j * d["magnetic flux density im e"]).mean(axis=1))
        corner = (d["current density re e"] + 1j * d["current density im e"])[cond]
        j.append(corner)
        xj.append((np.einsum("ab,ebi->eai", root, corner) * np.sqrt(volume[cond] / sigma)[:, None, None]).ravel())
    b, j, xj = np.array(b), np.array(j), np.array(xj)
    xb = (b * np.sqrt(volume * nu)[None, :, None]).reshape(n, -1)
    y = xj @ xj.T + 1j * w * (xb @ xb.T)
    direct = np.einsum("mei,nei,e->mn", dc.unit_e, j.mean(axis=2), volume[cond], optimize=True)
    check = float(abs(y - direct).max() / abs(y).max())
    z_sector = np.linalg.inv(y)
    z_sector = 0.5 * (z_sector + z_sector.T)
    z = mesh.sectors * z_sector
    # Fields per ampere: superpose the unit-voltage solutions with V = Z I.
    unit = Fields(first.points, first.body, volume,
                  np.tensordot(z_sector.T, b, axes=1), np.tensordot(z_sector.T, j, axes=1), cond)
    return Solution(frequency, z.real, z.imag / w, unit, check)


def superpose(m: Solution, currents) -> tuple[np.ndarray, np.ndarray]:
    """B in all elements and J in the conductor elements for given turn currents."""
    i = np.asarray(currents)
    return np.tensordot(i, m.fields.b, axes=1), np.tensordot(i, m.fields.j, axes=1)


def nodes(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(unique nodes, (elements, 4) node numbers) from per-element corner points."""
    unique, inverse = np.unique(np.round(points.reshape(-1, 3), 12), axis=0, return_inverse=True)
    return unique, inverse.reshape(len(points), 4)


def save_fields(m: Solution, mesh: MeshInfo, currents: dict[str, np.ndarray], path) -> None:
    """Write B and J of named current sets as cell data for ParaView.

    The sector is mirrored back to the complete transformer.  Under a mirror R
    the current of a ring around z turns into -R J, and therefore B into R B.
    """
    import meshio

    f = m.fields
    points, cells = nodes(f.points)
    mirrors = [np.array([*xy, 1.0]) for xy in MIRRORS[mesh.symmetry]]
    all_cells = []
    for k, r in enumerate(mirrors):
        c = cells if r.prod() > 0 else cells[:, [1, 0, 2, 3]]  # keep the orientation positive
        all_cells.append(c + k * len(points))
    data = {"body": [np.tile(f.body.astype(np.int32), len(mirrors))]}
    parts = [("", np.real)] if m.frequency == 0 else [(" re", np.real), (" im", np.imag)]
    for name, i in currents.items():
        b, j_cond = superpose(m, i)
        j = np.zeros((len(f.body), 3), dtype=j_cond.dtype)
        j[f.conductor] = j_cond.mean(axis=1)
        for suffix, part in parts:
            data[f"B{suffix} {name}"] = [np.concatenate([part(b) * r for r in mirrors]).astype(np.float32)]
            data[f"J{suffix} {name}"] = [np.concatenate([part(j) * r * r.prod() for r in mirrors]).astype(np.float32)]
    meshio.Mesh(np.concatenate([points * r for r in mirrors]), [("tetra", np.concatenate(all_cells))],
                cell_data=data).write(path)
