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
"""Reduce the turn matrix to winding groups (the kit's "matrix group" step)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .model import Design, Group


@dataclass
class TurnMatrix:
    """Impedance matrix of all turns at one frequency, from either solver.

    Mutual terms are positive when both currents flow in the same sense.
    """

    frequency: float
    r: np.ndarray  # ohm
    l: np.ndarray  # H

    @property
    def z(self) -> np.ndarray:
        return self.r + 2j * math.pi * self.frequency * self.l


def branches(design: Design, turns, groups: list[Group]) -> list[list[list[int]]]:
    """For each group, the turn indices of each parallel branch.

    The turns of a group are taken layer by layer and split into equal parts.
    """
    out = []
    for g in groups:
        members = [i for n in g.layers for i, t in enumerate(turns) if t.layer == n]
        if len(members) % g.branches:
            raise ValueError(f"group {g.name}: {len(members)} turns cannot be split into {g.branches} equal branches")
        size = len(members) // g.branches
        out.append([members[k * size:(k + 1) * size] for k in range(g.branches)])
    return out


def equal_sharing(matrix: np.ndarray, parts) -> np.ndarray:
    """Terminal matrix if all branches of a group carry the same current.

    This is what Maxwell's matrix post-processing assumes ("NumberOfBranches").
    """
    s = np.zeros((len(parts), matrix.shape[0]))
    for g, group in enumerate(parts):
        for b in group:
            s[g, b] = 1 / len(group)
    return s @ matrix @ s.T


def connected(matrix: np.ndarray, parts) -> np.ndarray:
    """Terminal matrix if the branches of a group are really connected in parallel.

    The currents then divide according to the impedances, and circulating
    currents appear.  Works on Z(f), or on L for the inductive limit.
    """
    all_branches = [b for group in parts for b in group]
    s = np.zeros((len(all_branches), matrix.shape[0]))
    for k, b in enumerate(all_branches):
        s[k, b] = 1
    zb = s @ matrix @ s.T
    c = np.zeros((len(all_branches), len(parts)))
    k = 0
    for g, group in enumerate(parts):
        c[k:k + len(group), g] = 1
        k += len(group)
    return np.linalg.inv(c.T @ np.linalg.inv(zb) @ c)


def turn_currents(parts, n_turns: int, group_currents) -> np.ndarray:
    """Turn currents for given terminal currents with equal sharing."""
    i = np.zeros(n_turns, dtype=np.result_type(np.asarray(group_currents), float))
    for g, group in enumerate(parts):
        for b in group:
            i[b] = group_currents[g] / len(group)
    return i


@dataclass
class Pair:
    """Two-winding quantities, seen from ``a`` with ``b`` as the other winding."""

    a: str
    b: str
    coupling: float
    ratio: float  # M / L_bb: ideal current ratio I_b / I_a with b shorted
    magnetizing: float  # M^2 / L_bb, H, referred to a
    leakage: float  # L_aa - M^2 / L_bb, H, all leakage referred to a


def pairs(names, l: np.ndarray) -> list[Pair]:
    out = []
    for i in range(len(names)):
        for k in range(i + 1, len(names)):
            m = l[i, k]
            main = m * m / l[k, k]
            out.append(Pair(names[i], names[k], float(m / np.sqrt(l[i, i] * l[k, k])), float(m / l[k, k]),
                            float(main), float(l[i, i] - main)))
    return out


def short_circuit(z: np.ndarray, a: int, b: int) -> complex:
    """Impedance at terminal a with terminal b shorted and the others open."""
    return complex(z[a, a] - z[a, b] * z[b, a] / z[b, b])
