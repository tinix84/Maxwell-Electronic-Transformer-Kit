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
"""Interactive 3-D view of the solution as one self-contained HTML file.

The file holds the surfaces of core and turns and the two mirror planes of the
symmetry sector.  The page mirrors them to the complete transformer, so the
planes serve as cut faces once a part of the model is taken away.
"""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

import numpy as np

from ..model import Design
from ..report import Result, terminal_table
from . import post
from .cores import MIRRORS
from .mesh import MeshInfo

_FACES = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])  # opposite to corner 0..3
_CORE, _AIR = 0, 1  # region numbers; the turns follow from 2 on


def _pack(array, dtype) -> str:
    return base64.b64encode(np.ascontiguousarray(array, dtype=dtype).tobytes()).decode("ascii")


def _weighted_percentile(values, weights, q) -> float:
    order = np.argsort(values)
    c = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(c, q * c[-1])])


class Viewer:
    def __init__(self, design: Design, mesh: MeshInfo, groups: list[str]):
        self.design, self.mesh, self.groups = design, mesh, groups
        self.frames: list[dict] = []
        self.geometry: dict | None = None

    # --- geometry, taken from the first solution --------------------------

    def _build(self, f: post.Fields) -> None:
        points, cells = post.nodes(f.points)
        points = points * 1e3  # mm
        region = np.full(len(cells), _AIR)
        region[f.body == self.mesh.core] = _CORE
        for k, t in enumerate(self.mesh.turns):
            region[f.body == t.body] = 2 + k

        faces = cells[:, _FACES].reshape(-1, 3)
        owner = np.repeat(np.arange(len(cells)), 4)
        key = np.sort(faces, axis=1)
        order = np.lexsort(key.T[::-1])
        same = (key[order][1:] == key[order][:-1]).all(axis=1)
        neighbour = np.full(len(faces), -1)  # region on the other side of the face
        a, b = order[:-1][same], order[1:][same]
        neighbour[a], neighbour[b] = region[owner[b]], region[owner[a]]

        tol = 1e-6 * np.abs(points).max()
        sectors = MIRRORS[self.mesh.symmetry]
        cut_x = any(sx < 0 for sx, _ in sectors)
        cut_y = any(sy < 0 for _, sy in sectors)
        xyz = points[faces]
        on_x = cut_x & (np.abs(xyz[:, :, 0]) < tol).all(axis=1)
        on_y = cut_y & (np.abs(xyz[:, :, 1]) < tol).all(axis=1)
        mine = region[owner]
        surface = (mine != _AIR) & (neighbour != mine) & ~on_x & ~on_y
        solid = points[np.unique(cells[region != _AIR])]
        lo, hi = solid.min(axis=0) - tol, solid.max(axis=0) + tol
        centre = xyz.mean(axis=1)
        groups = {"core": surface & (mine == _CORE), "turns": surface & (mine >= 2)}
        clip = {}
        for name, on, axis in (("cutX", on_x, 0), ("cutY", on_y, 1)):
            # Show air only within the outline of the solids on this plane.
            on = on & (neighbour == -1)
            here = solid[np.abs(solid[:, axis]) < tol]
            a, b = (here.min(axis=0) - tol, here.max(axis=0) + tol) if len(here) else (lo, hi)
            clip[name] = [a.tolist(), b.tolist()]
            groups[name] = on & ((xyz.max(axis=1) > a) & (xyz.min(axis=1) < b)).all(axis=1)

        # One vertex per (node, region), so that fields can jump at interfaces.
        used = np.zeros(len(faces), bool)
        for g in groups.values():
            used |= g
        n = len(points)
        code = mine[used][:, None] * n + faces[used]
        vertices, index = np.unique(code, return_inverse=True)
        index = index.reshape(-1, 3)
        row = np.cumsum(used) - 1
        # Nodal averages over all elements of the same region.
        corner_code = region[:, None] * n + cells
        slot = np.searchsorted(vertices, corner_code).clip(max=len(vertices) - 1)
        hit = vertices[slot] == corner_code
        self._slot, self._hit = slot[hit], hit
        self._weight = np.repeat(f.volume[:, None], 4, axis=1)[hit]
        self._total = np.bincount(self._slot, self._weight, len(vertices))
        self._region, self._elements = region, len(cells)
        area = 0.5 * np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
        self._area = np.bincount(index.ravel(), np.repeat(area[used] / 3, 3), len(vertices))
        self._vertex_region = vertices // n

        # Arrow positions: one face per grid cell on the cut planes.
        spacing = float((hi - lo).max()) * (2 if len(sectors) > 1 else 1) / 44
        arrows = []
        for name, axis in (("cutX", 0), ("cutY", 1)):
            a, b = clip[name]
            sel = np.flatnonzero(groups[name] & (mine < 2) & ((centre > a) & (centre < b)).all(axis=1))
            grid = np.round(centre[sel] / spacing).astype(int)
            distance = np.linalg.norm(centre[sel] - grid * spacing, axis=1)
            sel, grid = sel[np.argsort(distance)], grid[np.argsort(distance)]
            _, first = np.unique(grid, axis=0, return_index=True)
            arrows += [(i, axis) for i in sel[np.sort(first)]]
        self._arrow_owner = owner[[i for i, _ in arrows]] if arrows else np.zeros(0, int)
        self.geometry = {
            "vertices": _pack(points[vertices % n], "<f4"),
            "regions": _pack(self._vertex_region, "<u2"),
            "index": {k: _pack(index[row[g]], "<u4") for k, g in groups.items()},
            "arrows": _pack(centre[[i for i, _ in arrows]] if arrows else np.zeros((0, 3)), "<f4"),
            "arrowPlanes": _pack([axis for _, axis in arrows], "<u1"),
            "arrowSize": spacing,
            "box": [lo.tolist(), hi.tolist()],
            "clip": clip,
        }

    # --- one frame per frequency ------------------------------------------

    def _nodal(self, corners: np.ndarray) -> np.ndarray:
        """Amplitude of the nodal average of a complex field given at (element, corner)."""
        out = np.zeros(len(self._total))
        for k in range(3):
            v = corners[..., k][self._hit] * self._weight
            re, im = (np.bincount(self._slot, part, len(self._total)) / self._total for part in (v.real, v.imag))
            out += re**2 + im**2
        return np.sqrt(out)

    def add(self, m: post.Solution, current_sets: dict[str, np.ndarray]) -> None:
        f = m.fields
        if self.geometry is None:
            self._build(f)
        cases = []
        for name, currents in current_sets.items():
            b, j = post.superpose(m, currents)
            b_nodes = self._nodal(np.broadcast_to(b[:, None], (len(b), 4, 3)))
            full = np.zeros((self._elements, 4, 3), dtype=j.dtype)
            full[f.conductor] = j
            j_nodes = self._nodal(full)
            metal = self._vertex_region >= 2
            value = np.where(metal, j_nodes, b_nodes)
            peak = {k: float(value[s].max()) or 1.0 for k, s in (("B", ~metal), ("J", metal))}
            scaled = value / np.where(metal, peak["J"], peak["B"])
            vectors = b[self._arrow_owner]
            cases.append({
                "name": name,
                "values": _pack(np.round(scaled * 65535), "<u2"),
                "peakB": peak["B"], "peakJ": peak["J"],
                "topB": _weighted_percentile(value[~metal], self._area[~metal], 0.98),
                "topJ": _weighted_percentile(value[metal], self._area[metal], 0.98),
                "arrowRe": _pack(vectors.real, "<f4"),
                "arrowIm": _pack(np.imag(vectors) if np.iscomplexobj(vectors) else np.zeros(vectors.shape), "<f4"),
            })
        self.frames.append({"frequency": m.frequency, "surface": m.surface, "cases": cases})

    def write(self, path, result: Result) -> None:
        d = self.design
        primary = {n for n, g in zip(self.groups, d.analysis.all_groups()) if set(g.layers) & set(d.analysis.primary)}
        winding_of = {i: name for name, group in zip(self.groups, result.parts) for b in group for i in b}
        a, tag = self.groups[0], "_".join(self.groups[:2])
        figures = []
        for row in terminal_table(result):
            line = [["L " + a, row[f"L_{a}_H"], "H"], ["R " + a, row[f"R_{a}_ohm"], "Ω"]]
            if len(self.groups) > 1:
                line += [["Leakage", row[f"Lleak_{tag}_H"], "H"], [f"R, {self.groups[1]} shorted", row[f"Rsc_{tag}_ohm"], "Ω"]]
            figures.append(line)
        data = {
            "title": f"{d.core_type} core, {len(self.mesh.turns)} turns",
            "subtitle": f"{d.supplier + ', ' if d.supplier else ''}{d.analysis.core_material}, "
                        + (f"gap {d.gap:g} mm, " if d.gap_location else "no gap, ")
                        + f"{self.mesh.tetrahedra * self.mesh.sectors:,} tetrahedra in the complete model",
            "symmetry": self.mesh.symmetry,
            "mirrors": MIRRORS[self.mesh.symmetry],
            "turns": [{"name": label, "winding": winding_of.get(i, ""), "primary": winding_of.get(i, "") in primary}
                      for i, label in enumerate(result.labels)],
            "geometry": self.geometry,
            "frames": self.frames,
            "figures": figures,
        }
        template = (Path(__file__).parent / "view3d.html").read_text(encoding="utf-8")
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
        if not math.isfinite(sum(c["peakB"] + c["peakJ"] for fr in self.frames for c in fr["cases"])):
            raise ValueError("the field solution is not finite")
        Path(path).write_text(template.replace("/*DATA*/null", text), encoding="utf-8")
