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
    surface: bool = False  # the current density is the one at the conductor surface
    skin: _Skin | None = field(default=None, repr=False)  # with surface impedance only
    surface_e: np.ndarray | None = field(default=None, repr=False)  # (turns, triangles, corners, 3): V/m per ampere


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


@dataclass
class _Skin:
    """Triangles between conductors and their surroundings."""

    element: np.ndarray  # tetrahedron on the outer side
    corner: np.ndarray  # (triangles, 3): its corners on the triangle
    turn: np.ndarray
    area: np.ndarray
    normal: np.ndarray
    gradient: np.ndarray  # (triangles, 3, 3) of the three nodal functions in the surface
    inner: np.ndarray  # tetrahedron on the conductor side
    node: np.ndarray  # (triangles, 3): node numbers


_FACES = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])


def _skin(points: np.ndarray, body: np.ndarray, mesh: MeshInfo) -> tuple[_Skin, np.ndarray]:
    _, cells = nodes(points)
    turn = np.full(len(cells), -1)
    for k, t in enumerate(mesh.turns):
        turn[body == t.body] = k
    faces = np.sort(cells[:, _FACES].reshape(-1, 3), axis=1)
    order = np.lexsort(faces.T[::-1])
    same = (faces[order][1:] == faces[order][:-1]).all(axis=1)
    a, b = order[:-1][same], order[1:][same]
    a, b = np.concatenate([a, b]), np.concatenate([b, a])
    keep = (turn[a // 4] < 0) & (turn[b // 4] >= 0)
    a, b = a[keep], b[keep]
    element, corner = a // 4, _FACES[a % 4]
    p = points[element[:, None], corner]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    double = np.linalg.norm(n, axis=1)
    n /= double[:, None]
    # Gradient of the nodal function of corner i: normal x opposite edge / (2 area).
    gradient = np.stack([np.cross(n, p[:, (i + 2) % 3] - p[:, (i + 1) % 3]) for i in range(3)], axis=1) / double[:, None, None]
    node = cells[element[:, None], corner]
    return _Skin(element, corner, turn[b // 4], double / 2, n, gradient, b // 4, node), cells


def harmonic_skin(files, mesh: MeshInfo, mu_r: float, sigma: float, frequency: float, dc: Solution) -> Solution:
    """Like ``harmonic`` for conductors that are represented by the impedance of their surface.

    With the surface impedance Zs = (1 + j) / (sigma delta) and E = -j w A - grad V:
        Y_mn = int E_m.E_n / Zs dS + j w int nu B_m.B_n dV   (outside the conductors).
    The current also follows from I_m = -int grad V_m . E_n / Zs dS on turn m.
    """
    first = vtu.read(files[0])
    if first.points.shape != dc.fields.points.shape or not np.allclose(first.points, dc.fields.points):
        raise ValueError("the static and the harmonic run must use the same mesh")
    volume, nu, cond = _geometry(mesh, first, mu_r)
    s, cells = _skin(first.points, first.body, mesh)
    n, w = len(files), 2 * math.pi * frequency
    y_surface = sigma * math.sqrt(2 / (w * MU0 * sigma)) / (1 + 1j)
    root = np.linalg.cholesky((np.ones((3, 3)) + np.eye(3)) / 12).T
    b, e, xe, slope = [], [], [], []
    for f in files:
        d = vtu.read(f).data
        b.append((d["magnetic flux density re e"] + 1j * d["magnetic flux density im e"]).mean(axis=1))
        a = (d["magnetic vector potential re e"] + 1j * d["magnetic vector potential im e"])[s.element[:, None], s.corner]
        v = (d["av re"] + 1j * d["av im"])[s.element[:, None], s.corner]
        a -= np.einsum("tcj,tj->tc", a, s.normal)[..., None] * s.normal[:, None]
        grad = np.einsum("tc,tcj->tj", v, s.gradient)
        field_ = -1j * w * a - grad[:, None]
        e.append(field_)
        slope.append(grad)
        xe.append((np.einsum("ab,tbj->taj", root, field_) * np.sqrt(s.area)[:, None, None]).ravel())
    b, e, xe = np.array(b), np.array(e), np.array(xe)
    b[:, cond] = 0  # no field inside
    xb = (b * np.sqrt(volume * nu)[None, :, None]).reshape(n, -1)
    y = y_surface * (xe @ xe.T) + 1j * w * (xb @ xb.T)
    direct = np.array([-np.einsum("tj,ntj,t->n", slope[m] * (s.turn == m)[:, None], e.mean(axis=2), s.area)
                       for m in range(n)]) * y_surface
    check = float(abs(y - direct).max() / abs(y).max())
    z_sector = np.linalg.inv(y)
    z_sector = 0.5 * (z_sector + z_sector.T)
    z = mesh.sectors * z_sector
    # For display: density at the surface, averaged at the nodes of the conductors.
    count = cells.max() + 1
    weight = np.repeat(s.area, 3)
    total = np.maximum(np.bincount(s.node.ravel(), weight, count), 1e-300)
    j = np.empty((n, cond.sum(), 4, 3), complex)
    for k in range(3):
        for m in range(n):
            q = sigma * e[m, :, :, k].ravel() * weight
            nodal = (np.bincount(s.node.ravel(), q.real, count) + 1j * np.bincount(s.node.ravel(), q.imag, count)) / total
            j[m, :, :, k] = nodal[cells[cond]]
    unit = Fields(first.points, first.body, volume,
                  np.tensordot(z_sector.T, b, axes=1), np.tensordot(z_sector.T, j, axes=1), cond)
    return Solution(frequency, z.real, z.imag / w, unit, check, surface=True, skin=s,
                    surface_e=np.tensordot(z_sector.T, e, axes=1))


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
            data[f"{'surface ' if m.surface else ''}J{suffix} {name}"] = [np.concatenate([part(j) * r * r.prod() for r in mirrors]).astype(np.float32)]
    meshio.Mesh(np.concatenate([points * r for r in mirrors]), [("tetra", np.concatenate(all_cells))],
                cell_data=data).write(path)
