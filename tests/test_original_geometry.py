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
"""The Elmer geometry against the kit's own core scripts.

The core scripts run in IronPython with a recorder in place of Maxwell's CAD
functions.  The recorded calls are repeated with gmsh and compared.
"""

import json
import math
import sys
from pathlib import Path

import gmsh
import pytest

from etk import library
from etk.elmer import cores, windings
from etk.maxwell.solve import parameters
from etk.model import Design, Layer, Winding
from etk.rules import layout, window

sys.path.insert(0, str(Path(__file__).parent / "original"))
import ironpython  # noqa: E402

CORES = library.load_cores()["Ferroxcube"]
CASES = [(kind, gap, rect) for kind in sorted(library.core_dim_count()) for gap, rect in ((1, True), (2, False), (3, True))]


def design(kind, gap, rect):
    models = list(CORES[kind].values())
    dims = models[len(models) // 2]
    d = Design(kind, dims, gap_location=gap, gap=round(0.02 * max(dims), 3))
    w = window(d)
    s = round(min(w.slot_width, w.slot_height) / 6, 3)
    layer = Layer(0.8 * s, 0.5 * s, 2, 0.1 * s) if rect else Layer(s, s, 2, 0.1 * s, 8)
    d.winding = Winding("topdown" if rect else "concentric", [layer, layer], 0.02 * s, 0.02 * s, 0.05 * s, 0.2 * s)
    return d


def record(d, folder):
    (folder / "CoreUDM_defprops.txt").write_text(parameters(d))
    ironpython.run("record_udm.py", library.data_dir(), f"UDM{d.core_type}Core", folder / "calls.json", temporary=folder)
    return json.loads((folder / "calls.json").read_text())["calls"]


def regular(center, start, n):
    """Corners of a regular polygon around the z axis through ``center``."""
    r, a = math.hypot(start[0] - center[0], start[1] - center[1]), math.atan2(start[1] - center[1], start[0] - center[0])
    return [(center[0] + r * math.cos(a + 2 * math.pi * k / n), center[1] + r * math.sin(a + 2 * math.pi * k / n))
            for k in range(int(n))]


def area(p):
    return 0.5 * abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])))


class Replay:
    """Core solids in gmsh; turns as numbers (volume, box), for which no solid is needed."""

    def __init__(self, calls):
        self.solid, self.sketch, self.edge, self.names, self.turns = {}, {}, {}, {}, {}
        for name, result, args in calls:
            method = getattr(self, name, None)
            if method:
                method(result, *args)
            else:
                assert name.startswith("Set"), name

    def CreateBox(self, i, p, size):
        p = [a + min(s, 0) for a, s in zip(p, size)]
        self.solid[i] = [(3, gmsh.model.occ.addBox(*p, *map(abs, size)))]

    def CreatePolyhedron(self, i, axis, center, start, n, height):
        assert axis == "ZAxis"
        self.solid[i] = [cores._prism(regular(center, start, n), center[2], height)]

    def Unite(self, _, parts):
        self.solid[parts[0]] = cores._fuse([s for p in parts for s in self.solid[p]])

    def Subtract(self, _, parts, tools):
        if parts[0] in self.sketch:
            self.sketch[parts[0]]["hole"] = self.sketch[tools[0]]["points"]
        else:
            self.solid[parts[0]] = cores._cut(self.solid[parts[0]], [s for t in tools for s in self.solid[t]])

    def DuplicateAndMirror(self, i, part, point, normal):
        self.solid[i] = gmsh.model.occ.copy(self.solid[part])
        gmsh.model.occ.mirror(self.solid[i], *normal, -sum(a * b for a, b in zip(point, normal)))

    def GetEdgeIDFromPosition(self, i, position):
        self.edge[i] = position

    def Fillet(self, _, part_and_edges, options):
        part, edges = part_and_edges[0], [self.edge[e] for e in part_and_edges[1]]
        radius = options[2]
        # Only straight edges are filleted; the coordinate that is mid-way on the edge names its axis.
        for axis in (0, 1, 2):
            try:
                self.solid[part] = cores._fillet(self.solid[part], radius, axis, edges)
                return
            except RuntimeError:
                pass
        raise AssertionError("fillet edges not found")

    def CreatePolyline(self, i, definition):
        self.sketch[i] = {"points": [tuple(p[:2]) for p in definition[0]], "z": definition[0][0][2]}

    def CreateRegularPolygon(self, i, plane, center, start, n, filled):
        if plane == "XYPlane":
            self.sketch[i] = {"points": regular(center, start, n), "z": center[2]}
        else:  # conductor cross-section in the plane y = 0
            r = math.hypot(start[0] - center[0], start[2] - center[2])
            corners = [(center[0] + r * math.cos(2 * math.pi * k / n), center[2] + r * math.sin(2 * math.pi * k / n))
                       for k in range(int(n))]
            self.sketch[i] = {"profile": corners}

    def CreateRectangle(self, i, plane, start, size, filled):
        x, z = start[0], start[2]  # size = [along z, along x]
        self.sketch[i] = {"profile": [(x, z), (x + size[1], z), (x + size[1], z + size[0]), (x, z + size[0])]}

    def SweepAlongPath(self, _, profile, path, options):
        p, way = self.sketch[profile]["profile"], self.sketch[path]["points"]
        way = [q for k, q in enumerate(way) if math.dist(q, way[k - 1]) > 1e-9]
        # A profile centred on the path sweeps area x length, whatever the corners are.
        assert (min(x for x, _ in p) + max(x for x, _ in p)) / 2 == pytest.approx(min(x for x, _ in way), rel=1e-9)
        length = sum(math.dist(a, b) for a, b in zip(way, way[1:] + way[:1]))
        half = (max(x for x, _ in p) - min(x for x, _ in p)) / 2
        self.turns[profile] = {
            "volume": area(p) * length, "z": [min(z for _, z in p), max(z for _, z in p)],
            "x": max(x for x, _ in way) + half, "y": max(y for _, y in way) + half}

    def SweepAlongVector(self, _, sketch, vector, options):
        s = self.sketch.pop(sketch)
        if "hole" not in s:  # part of a PQ or RM core
            points = [q for k, q in enumerate(s["points"]) if math.dist(q, s["points"][k - 1]) > 1e-9]
            self.solid[sketch] = [cores._prism(points, s["z"], vector[2])]
            return
        z = sorted((s["z"], s["z"] + vector[2]))
        self.turns[sketch] = {"volume": (area(s["points"]) - area(s["hole"])) * (z[1] - z[0]), "z": z,
                              "x": max(x for x, _ in s["points"]), "y": max(y for _, y in s["points"])}

    def Translate(self, _, part, vector):
        if part in self.turns:
            t = self.turns[part]
            t["x"], t["y"], t["z"] = t["x"] + vector[0], t["y"] + vector[1], [z + vector[2] for z in t["z"]]
        else:
            gmsh.model.occ.translate(self.solid[part], *vector)

    def SetPartName(self, _, name, part):
        self.names[name] = part


def properties(solids):
    """Volume, first moments and moments of inertia about the origin."""
    occ = gmsh.model.occ
    total = [0.0] * 10
    for dim, tag in solids:
        v, c, m = occ.getMass(dim, tag), occ.getCenterOfMass(dim, tag), occ.getMatrixOfInertia(dim, tag)
        shift = [v * (c[1]**2 + c[2]**2), v * (c[0]**2 + c[2]**2), v * (c[0]**2 + c[1]**2)]
        values = [v, *(v * x for x in c), *(m[k] + s for k, s in zip((0, 4, 8), shift)),
                  m[1] - v * c[0] * c[1], m[2] - v * c[0] * c[2], m[5] - v * c[1] * c[2]]
        total = [a + b for a, b in zip(total, values)]
    return total


@ironpython.needed
@pytest.mark.parametrize("kind, gap, rect", CASES)
def test_same_core_and_turns_as_the_original_scripts(kind, gap, rect, tmp_path):
    d = design(kind, gap, rect)
    calls = record(d, tmp_path)
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        old = Replay(calls)
        original = properties([s for n, p in old.names.items() if "Core" in n for s in old.solid[p]])
        gmsh.clear()
        ported = properties(cores.build(d))
        size = max(d.dims)
        scale = [1, *[size] * 3, *[size**2] * 6]
        for a, b, unit in zip(ported, original, scale):
            assert a / unit == pytest.approx(b / unit, abs=1e-6 * original[0])
    finally:
        gmsh.finalize()

    turns = layout(d)
    assert {t.name for t in turns} == {n for n in old.names if n.startswith("Layer")}
    win = window(d)
    leg_y = win.leg_x if win.leg == "round" else win.leg_y
    for t in turns:
        o = old.turns[old.names[t.name]]
        volume = windings.conductor_area(t) * windings.mean_turn_length(d, t)
        # Around rectangular legs the original draws the outer corners with slightly different facets.
        assert volume == pytest.approx(o["volume"], rel=1e-6 if win.leg == "round" else 0.005)
        assert [t.z - t.height / 2, t.z + t.height / 2] == pytest.approx(o["z"], abs=1e-6)
        assert win.leg_x / 2 + t.offset + t.width / 2 == pytest.approx(o["x"], abs=1e-6)
        assert win.y0 + leg_y / 2 + t.offset + t.width / 2 == pytest.approx(o["y"], abs=1e-6)
