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
"""Results in one form for the 2-D and the 3-D model, to compare them in detail.

Field maps on the two mirror planes: "window" is the plane through the core window,
"end" the plane at right angles to it, where the winding is outside the core.
Files: cuts_<frequency>.npz.

Loss and magnetic energy inside and outside the core.  Inside is where the turns
have core on both sides: |y| < D6 / 2 for a rectangular leg, the angle that the
outer legs cover for a round one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .. import circuit, rules
from ..model import Design
from . import cores

AIR, CORE, CONDUCTOR = 0, 1, 2
INSIDE, OUTSIDE = "inside the core", "outside the core"
MU0 = 4e-7 * math.pi


@dataclass
class Cut:
    points: np.ndarray  # (triangles, 3, 2): distance from the leg and z, mm
    kind: np.ndarray
    b: np.ndarray  # |B|, T


def save(path, cuts: dict[str, Cut]) -> None:
    np.savez_compressed(path, **{f"{name}_{key}": value for name, c in cuts.items()
                                 for key, value in (("points", c.points.astype(np.float32)), ("kind", c.kind.astype(np.int8)),
                                                    ("b", c.b.astype(np.float32)))})


def load(path) -> dict[str, Cut]:
    with np.load(path) as d:
        return {n: Cut(d[f"{n}_points"], d[f"{n}_kind"], d[f"{n}_b"]) for n in ("window", "end") if f"{n}_points" in d}


def shorted(m, parts, n_turns: int) -> np.ndarray:
    """Peak turn currents for 1 A in the first group with the second one shorted (at DC: compensated)."""
    z = circuit.equal_sharing(m.z if m.frequency else m.l, parts)
    i = np.zeros(len(parts), z.dtype)
    i[0], i[1] = 1.0, -z[1, 0] / z[1, 1]
    return circuit.turn_currents(parts, n_turns, i)


def entry(frequency: float, loss: dict[str, np.ndarray], energy: dict[str, float]) -> dict:
    """R and L that belong to each place; their sums are the values between the terminals."""
    return {"frequency_Hz": frequency,
            "R_ohm": {k: float(v.sum()) for k, v in loss.items()},
            "L_H": {k: float(v) for k, v in energy.items()},
            "R_of_turns_ohm": {k: [float(x) for x in v] for k, v in loss.items()}}


# --- the 3-D side -----------------------------------------------------------


def region(design: Design):
    """Function that tells for points (n, 3) in m whether they are inside; None if the core has no such places."""
    win = rules.window(design)
    if design.core_type in ("E", "EI"):
        half = win.leg_y / 2 * 1e-3
        return lambda p: np.abs(p[:, 1]) < half
    if design.core_type in cores.ROUND:
        limit = cores.round_core(design).share * math.pi / 2
        return lambda p: np.arctan2(np.abs(p[:, 1]), np.abs(p[:, 0])) < limit
    return None


def split(m, mesh, inside, currents, mu_r: float, sigma: float) -> dict:
    """The entry above for a 3-D solution and given turn currents."""
    f, i, w = m.fields, np.asarray(currents), 2 * math.pi * m.frequency
    here = inside(f.points.mean(axis=1))
    nu = np.where(f.body == mesh.core, 1 / mu_r, 1.0) / MU0
    b = np.tensordot(i, f.b, axes=1)
    energy = mesh.sectors * nu * f.volume * (np.abs(b) ** 2).sum(axis=1)
    if m.surface:
        s = m.skin
        e = np.tensordot(i, m.surface_e, axes=1)
        square = (np.einsum("tcj,tdj,cd->t", e, e.conj(), (np.ones((3, 3)) + np.eye(3)) / 12).real * s.area)
        loss = mesh.sectors * square * sigma * math.sqrt(2 / (w * MU0 * sigma)) / 2
        turn, at = s.turn, inside(f.points[s.element[:, None], s.corner].mean(axis=1))
    else:
        j = np.tensordot(i, f.j, axes=1)
        n = j.shape[1]
        mass = np.ones((1, 1)) if n == 1 else (np.ones((n, n)) + np.eye(n)) / 20
        loss = mesh.sectors * np.einsum("eci,edi,cd->e", j, j.conj(), mass).real * f.volume[f.conductor] / sigma
        body, at = f.body[f.conductor], here[f.conductor]
        turn = np.full(len(body), -1)
        for k, t in enumerate(mesh.turns):
            turn[body == t.body] = k
    count, places = len(mesh.turns), ((INSIDE, True), (OUTSIDE, False))
    total = {name: float(energy[here == flag].sum()) for name, flag in places}
    if m.surface:  # the field in the skin holds as much energy as the loss per radian
        for name, flag in places:
            total[name] += float(loss[at == flag].sum()) / w
    return entry(m.frequency, {name: np.bincount(turn[at == flag], loss[at == flag], count) for name, flag in places}, total)


def mirror_planes(m, mesh, design: Design, currents) -> dict[str, Cut]:
    """Element faces of the 3-D model that lie on the mirror planes."""
    win, f = rules.window(design), m.fields
    b = np.linalg.norm(np.tensordot(np.asarray(currents), f.b, axes=1), axis=1)
    kind = np.where(f.conductor, CONDUCTOR, np.where(f.body == mesh.core, CORE, AIR))
    out = {}
    for name, axis, along, leg in (("window", 1, 0, win.leg_x / 2), ("end", 0, 1, win.leg_y / 2)):
        on = np.abs(f.points[:, :, axis]) < 1e-9
        cells = np.flatnonzero(on.sum(axis=1) == 3)
        if not len(cells):
            continue
        corner = f.points[cells][on[cells]].reshape(-1, 3, 3)
        out[name] = Cut(np.stack([np.abs(corner[..., along]) * 1e3 - leg, corner[..., 2] * 1e3], axis=-1), kind[cells], b[cells])
    return out
