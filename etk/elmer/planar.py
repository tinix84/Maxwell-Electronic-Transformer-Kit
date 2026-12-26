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
"""Two-dimensional Elmer model of transformers ("double 2-D").

A turn has two kinds of surroundings: core on all sides, and open air where the
core does not cover it.  One cross-section is solved for each, and the impedances
of both parts of the turn are added, because they are in series.

Rectangular leg (E, EI):
    window: plane x-z through the core window, for the straight parts of the turn
            inside the core.  They are 2 x D6 long.
    end:    the rest of the turn in front of the core.  At the distance r from the
            leg it is 2 x D3 + 2 pi r long.  That is the circumference of a ring of
            radius r + D3 / pi, so this part is solved as a ring.  Current and flux
            may then crowd on the short inner path, as they do in reality.

Round leg (RM, PQ, ETD, ...):
    window: ring with the outer legs all around, for the share of the circumference
            that they cover.
    end:    ring without outer legs, for the remaining share.  In the real core the
            flux of the leg passes to the outer legs through the yokes.  Here a
            return path far away from the winding does this.

The current flows normal to the section.  Turn n gets 1 V along its length l and
all others 0 V, for one turn after the other:

    curl(nu curl A) + j w sigma A = sigma V / l

A two-dimensional mesh can resolve the skin depth up to 10 MHz and more, which is
out of reach for volume elements in three dimensions.
"""

from __future__ import annotations

import contextlib
import io
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import gmsh
import numpy as np
from pyelmer import elmer

from .. import circuit, library, rules
from ..circuit import TurnMatrix
from ..model import Design
from ..options import RunOptions
from ..report import Result, terminal_table
from ..tabfile import format_frequency
from . import cores, cuts, runner, vtu, windings

MU0 = 4e-7 * math.pi
SECTIONS = ("window", "end")
UNSUPPORTED = ("the 2-D model covers E and EI cores with rectangular conductors, and RM, PQ, P, PH, ETD, EC, EQ and ER "
               "cores")
TITLES = {"window": "inside the core", "end": "outside the core"}
RETURN_PERMEABILITY = 1e4  # of the far return path


@dataclass
class Section:
    name: str
    folder: Path
    turns: list[rules.Turn]
    bodies: list[int]  # of the turns
    core: int
    air: int
    back: int  # far return path
    length: float | None  # of the conductors, mm; None for a ring, where it is 2 pi x
    share: float  # of the circumference that this section stands for
    leg: float  # x of the leg surface that the turns are placed from, mm
    has_return: bool
    nodes: int = 0


def supported(design: Design) -> bool:
    if design.core_type in ("E", "EI"):
        return not any(l.is_round for l in design.winding.layers)
    return design.core_type in cores.ROUND


def _round_boxes(design: Design, section: str, c: cores.RoundCore):
    """(ferrite, far return path) as rectangles (x, z, dx, dz)."""
    d, win = design.d, rules.window(design)
    gc, gs, t = cores._gaps(design, False)
    s = win.z_max
    h = (d(4) / 2 if design.core_type in ("P", "RM", "PQ") else d(4)) + t
    ferrite, back = [], []
    for sign in (1, -1):
        def box(x0, x1, z0, z1, where=ferrite):
            where.append((x0, min(sign * z0, sign * z1), x1 - x0, z1 - z0))

        box(c.hole, c.leg, t + gc, s)
        if section == "window":
            box(c.hole, c.wall_out, s, h)
            box(c.wall_in, c.wall_out, t + gs, s)
        else:
            box(c.hole, c.open_yoke, s, h)
            far, high, thick = 2.5 * c.wall_in, h + 1.5 * c.wall_in, 0.5 * c.wall_in
            box(c.hole, c.open_yoke, h, high, back)
            box(c.hole, far + thick, high, high + thick, back)
            box(far, far + thick, 0, high, back)
    return ferrite, back


def _core_boxes(design: Design, section: str):
    """Rectangles (x, z, dx, dz) of the ferrite."""
    d, g = design.d, design.gap
    gc = g if design.gap_location == 1 else 0.0
    gs = g if design.gap_location == 2 else 0.0
    t = g / 2 if design.gap_location == 3 else 0.0
    ei = design.core_type == "EI"
    h = d(5) / 2 if ei else d(5)  # half height of the closed window
    lower, upper = d(4) - d(5), d(8) if ei else d(4) - d(5)
    top = h + t  # z of the upper pole plane
    low = -h - t
    leg, side = d(3) / 2, (d(1) - d(2)) / 2
    join = top if ei else 0.0  # the plane where both core halves meet

    def half(x, dx, cut):
        """Leg from both yokes to the joint; the kit cuts an EI gap from the E part only."""
        if ei:
            return [(x, low, dx, join - 2 * t - cut - low)]
        parts = [(x, low, dx, -t - cut / 2 - low), (x, t + cut / 2, dx, top - t - cut / 2)]
        return parts if t or cut else [(x, low, dx, top - low)]

    if section == "window":
        plates = [(0, low - lower, d(1) / 2, lower), (0, top, d(1) / 2, upper)]
        return plates + half(0, leg, gc) + half(d(1) / 2 - side, side, gs)
    r = d(3) / math.pi
    return [(0, low - lower, r, lower), (0, top, r, upper)] + half(0, r, gc)


def _transfinite(x0, x1, z0, z1, blocks, first, inner, growth):
    """Structured quadrilaterals in the blocks of one conductor, graded towards its surface."""
    mesh = gmsh.model.mesh
    for surface in blocks:
        for _, c in gmsh.model.getBoundary([(2, surface)], oriented=False):
            (_, a), (_, b) = gmsh.model.getBoundary([(1, c)], oriented=True)
            p, q = gmsh.model.getValue(0, a, []), gmsh.model.getValue(0, b, [])
            axis = 0 if abs(p[0] - q[0]) > abs(p[1] - q[1]) else 1
            lo, hi = (x0, x1) if axis == 0 else (z0, z1)
            length = abs(p[axis] - q[axis])
            at_p = min(abs(p[axis] - lo), abs(p[axis] - hi)) < 1e-9
            at_q = min(abs(q[axis] - lo), abs(q[axis] - hi)) < 1e-9
            if at_p == at_q:  # middle block
                mesh.setTransfiniteCurve(c, max(math.ceil(length / inner - 1e-6), 1) + 1)
                continue
            rate = growth if axis else 1.6  # along the conductor the field changes at the edges only
            n = math.ceil(math.log(1 + length * (rate - 1) / first) / math.log(rate) - 1e-6)
            mesh.setTransfiniteCurve(c, n + 1, "Progression", rate if at_p else -rate)
        mesh.setTransfiniteSurface(surface)
        mesh.setRecombine(2, surface)


def _wire_blocks(t: rules.Turn, x: float):
    """Trapezoids around an inner polygon: [corner points], the inner polygon last."""
    outline = windings._outline(t, False)
    outer, inner = [[(x + k * r, t.z + k * z) for r, z in outline] for k in (1.0, 0.45)]
    n = len(outline)
    return [[outer[i], outer[(i + 1) % n], inner[(i + 1) % n], inner[i]] for i in range(n)] + [inner]


def _wire_mesh(t: rules.Turn, x: float, blocks, first, growth):
    """Structured rings under the surface of a round wire, triangles in its middle."""
    mesh = gmsh.model.mesh
    for surface in blocks[:-1]:
        for _, c in gmsh.model.getBoundary([(2, surface)], oriented=False):
            ends = [gmsh.model.getValue(0, p, []) for _, p in gmsh.model.getBoundary([(1, c)], oriented=True)]
            p, q = (math.dist((x, t.z), e[:2]) for e in ends)
            if abs(p - q) < 1e-6:
                mesh.setTransfiniteCurve(c, 4)
                continue
            n = math.ceil(math.log(1 + abs(p - q) * (growth - 1) / first) / math.log(growth) - 1e-6)
            mesh.setTransfiniteCurve(c, max(n, 2) + 1, "Progression", growth if p > q else -growth)
        mesh.setTransfiniteSurface(surface)
        mesh.setRecombine(2, surface)


def build(design: Design, section: str, folder, first: float, inner: float = 0.8, growth: float = 1.2,
          wall: float = 0.1) -> Section:
    """Mesh one section.  Element sizes in mm: ``first`` across the conductor surface, ``inner`` along
    flat conductors, ``wall`` on the core around the window."""
    if not supported(design):
        raise ValueError(UNSUPPORTED)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    win, turns = rules.window(design), rules.layout(design)
    if win.leg == "round":
        shape = cores.round_core(design)
        boxes, back = _round_boxes(design, section, shape)
        leg, length = win.leg_x / 2, None
        share = shape.share if section == "window" else 1 - shape.share
    else:
        boxes, back = _core_boxes(design, section), []
        leg = win.leg_x / 2 if section == "window" else win.leg_x / math.pi
        length, share = (2 * win.leg_y if section == "window" else None), 1.0
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("section")
    try:
        occ = gmsh.model.occ
        ferrite = [(2, occ.addRectangle(x, z, 0, dx, dz)) for x, z, dx, dz in boxes + back]
        blocks, frames = [], []
        for t in turns:
            x0, x1 = leg + t.offset - t.width / 2, leg + t.offset + t.width / 2
            z0, z1 = t.z - t.height / 2, t.z + t.height / 2
            frames.append((x0, x1, z0, z1))
            if t.segments is None:
                edge = min(0.5, t.width / 3)
                xs, zs = [x0, x0 + edge, x1 - edge, x1], [z0, (z0 + z1) / 2, z1]
                blocks.append([(2, occ.addRectangle(a, c, 0, b - a, d - c))
                               for a, b in zip(xs, xs[1:]) for c, d in zip(zs, zs[1:])])
            else:
                blocks.append([(2, _polygon(p)) for p in _wire_blocks(t, leg + t.offset)])
        every = boxes + back
        right = max([x + dx for x, _, dx, _ in every] + [f[1] for f in frames])
        lo, hi = min(b[1] for b in every), max(b[1] + b[3] for b in every)
        pad = library.region_padding()
        px, pz = 2 * right * pad, (hi - lo) * pad
        region = (2, occ.addRectangle(0, lo - pz, 0, right + px, hi - lo + 2 * pz))
        flat = [b for bs in blocks for b in bs]
        _, children = occ.fragment([region], ferrite + flat)
        occ.synchronize()
        core_s = sorted({t for c in children[1:1 + len(boxes)] for _, t in c})
        back_s = sorted({t for c in children[1 + len(boxes):1 + len(ferrite)] for _, t in c})
        pieces = iter(children[1 + len(ferrite):])
        turn_s = [[t for _ in bs for _, t in next(pieces)] for bs in blocks]
        taken = set(core_s) | set(back_s) | {s for ss in turn_s for s in ss}
        air_s = sorted({t for _, t in gmsh.model.getEntities(2)} - taken)

        size = max(abs(x) for x in design.dims)
        gmsh.model.mesh.setSize(gmsh.model.getEntities(0), size / 20)
        gmsh.model.mesh.setSize(gmsh.model.getBoundary([(2, s) for s in core_s], combined=False, oriented=False,
                                                       recursive=True), size / 100)
        # The core faces the conductors at a small distance, so its wall needs a fine mesh there.
        mine = {p for ss in turn_s for _, p in gmsh.model.getBoundary([(2, s) for s in ss], combined=False,
                                                                      oriented=False, recursive=True)}
        low, high, right_end = -win.z_max - 0.01, win.z_max + 0.01, max(f[1] for f in frames) + 2 * win.slot_width
        around = [p for p in gmsh.model.getEntitiesInBoundingBox(1e-3, low, -1, right_end, high, 1, 0) if p[1] not in mine]
        if section == "window":
            around = [p for p in around if gmsh.model.getValue(0, p[1], [])[0] < win.r_outer + 0.01]
        gmsh.model.mesh.setSize(around, wall)
        gmsh.option.setNumber("Mesh.MeshSizeMax", size / 20)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        structured = []
        for t, f, ss in zip(turns, frames, turn_s):
            if t.segments is None:
                _transfinite(*f, ss, first, inner, growth)
                structured += ss
            else:
                _wire_mesh(t, leg + t.offset, ss, first, growth)
                structured += ss[:-1]

        # Elmer numbers the bodies without gaps, so the optional one comes last.
        for number, surfaces, name in ((1, core_s, "core"), (2, air_s, "air"), (3 + len(turns), back_s, "return")):
            if surfaces:
                gmsh.model.addPhysicalGroup(2, surfaces, number, name)
        bodies = []
        for k, (t, ss) in enumerate(zip(turns, turn_s), 3):
            gmsh.model.addPhysicalGroup(2, ss, k, t.name)
            bodies.append(k)
        # A = 0 on the symmetry plane and on the outer boundary.
        outer = [c for _, c in gmsh.model.getBoundary([(2, s) for _, s in gmsh.model.getEntities(2)], oriented=False)]
        gmsh.model.addPhysicalGroup(1, outer, 1, "outer")
        gmsh.model.mesh.generate(2)
        gmsh.model.mesh.setOrder(2)
        # Opposite sides with different divisions would silently give a coarse triangle mesh.
        if any(len(kinds) != 1 or kinds[0] != 10 for s in structured
               for kinds in [gmsh.model.mesh.getElements(2, s)[0]]):
            raise RuntimeError("a conductor of the 2-D model could not be meshed with rectangles")
        gmsh.write(str(folder / "case.msh"))
        n = len(gmsh.model.mesh.getNodes()[0])
        return Section(section, folder, turns, bodies, 1, 2, 3 + len(turns), length, share, leg, bool(back), n)
    finally:
        gmsh.model.remove()
        if started:
            gmsh.finalize()


def _polygon(points) -> int:
    occ = gmsh.model.occ
    p = [occ.addPoint(x, z, 0) for x, z in points]
    return occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(a, b) for a, b in zip(p, p[1:] + p[:1])])])


def write_case(s: Section, folder, mu_r: float, sigma: float, frequency: float) -> None:
    """case.sif: 1 V on one turn after the other.  Frequency 0: magnetostatics."""
    folder.mkdir(parents=True, exist_ok=True)
    harmonic = frequency > 0
    sim = elmer.Simulation()
    base = Path(os.path.relpath(s.folder, folder)).as_posix()
    sim.header["Mesh DB"] = f'"{base}" "case"'
    sim.header["Results Directory"] = '"."'
    sim.settings = {
        "Max Output Level": 5, "Coordinate System": "Cartesian 2D" if s.length else "Axi Symmetric", "Coordinate Scaling": "Real 1.0e-3",
        "Simulation Type": "Scanning", "Timestep Intervals": len(s.turns), "Timestep Sizes": "Real 1.0",
        "Output Intervals": 1, "Steady State Max Iterations": 1,
    }
    if harmonic:
        sim.settings["Angular Frequency"] = f"Real {2 * math.pi * frequency:.12e}"
    field = elmer.Solver(sim, "field", {
        "Equation": "MgDyn2D",
        "Procedure": '"MagnetoDynamics2D" "%s"' % ("MagnetoDynamics2DHarmonic" if harmonic else "MagnetoDynamics2D"),
        "Variable": "Potential[Potential re:1 Potential im:1]" if harmonic else "Potential",
        "Nonlinear System Max Iterations": 1,
        "Linear System Solver": "Direct", "Linear System Direct Method": "umfpack",
        "Linear System Refactorize": "Logical False",
    })
    output = elmer.Solver(sim, "output", {
        "Exec Solver": "After Timestep", "Equation": "ResultOutput",
        "Procedure": '"ResultOutputSolve" "ResultOutputSolver"', "Output File Name": "fields",
        "Vtu Format": "Logical True", "Save Geometry Ids": "Logical True", "Save Bulk Only": "Logical True",
    })
    equation = elmer.Equation(sim, "field", [field, output])
    air = elmer.Material(sim, "air", {"Relative Permeability": "Real 1.0"})
    core = elmer.Material(sim, "ferrite", {"Relative Permeability": f"Real {mu_r:.9g}"})
    # The static solver has no eddy currents; its conductivity is not needed.
    metal = elmer.Material(sim, "conductor", {"Relative Permeability": "Real 1.0",
                                              **({"Electric Conductivity": f"Real {sigma:.9g}"} if harmonic else {})})

    # The field files number the bodies in the order of this file; it must be the order of the mesh.
    def body(name, number, material, force=None):
        assert number == len(sim.bodies) + 1
        b = elmer.Body(sim, name, [number])
        b.material, b.equation, b.body_force = material, equation, force

    body("core", s.core, core)
    body("air", s.air, air)
    for k, (t, number) in enumerate(zip(s.turns, s.bodies), 1):
        length = f"{s.length * 1e-3:.12e}" if s.length else "(2*pi*tx(0))"
        source = f'Variable Coordinate 1, time\n    Real MATC "{sigma:.12e}/{length}*(abs(tx(1)-{k})<0.5)"'
        body(t.name, number, metal, elmer.BodyForce(sim, t.name, {"Current Density": source}))
    if s.has_return:
        body("return", s.back, elmer.Material(sim, "return", {"Relative Permeability": f"Real {RETURN_PERMEABILITY}"}))
    zero = {"Potential re": "Real 0.0", "Potential im": "Real 0.0"} if harmonic else {"Potential": "Real 0.0"}
    elmer.Boundary(sim, "outer", [1], zero)
    with contextlib.redirect_stdout(io.StringIO()):
        sim.write_startinfo(str(folder))
        sim.write_sif(str(folder))


@dataclass
class Points:
    """Integration points of all elements."""

    x: np.ndarray  # distance from the axis, m
    z: np.ndarray
    body: np.ndarray
    weight: np.ndarray  # m2
    cells: list  # (node numbers, shape functions, their derivatives) per element type
    xy: np.ndarray  # nodes, m
    node_body: np.ndarray  # a conductor if the node lies on one

    def values(self, nodal: np.ndarray) -> np.ndarray:
        return np.concatenate([np.einsum("qc,ec->eq", n, nodal[c]).ravel() for c, n, _ in self.cells])

    def flux_density(self, nodal: np.ndarray, ring: bool) -> np.ndarray:
        """(B_x, B_z) of the potential normal to the section."""
        grad = np.concatenate([np.einsum("eqci,ec->eqi", g, nodal[c]).reshape(-1, 2) for c, _, g in self.cells])
        if ring:  # B_z = d(x A)/dx / x
            grad[:, 0] += self.values(nodal) / self.x
        return np.stack([grad[:, 1], -grad[:, 0]], axis=1)


def _triangle(u, v):
    """Shape functions of the 6-node triangle and their derivatives, in VTK order."""
    w = 1 - u - v
    return ([w * (2 * w - 1), u * (2 * u - 1), v * (2 * v - 1), 4 * w * u, 4 * u * v, 4 * v * w],
            [(1 - 4 * w, 1 - 4 * w), (4 * u - 1, 0), (0, 4 * v - 1),
             (4 * (w - u), -4 * u), (4 * v, 4 * u), (-4 * v, 4 * (w - v))])


def _rectangle(u, v):
    """The same for the 9-node quadrilateral."""
    n = [[t * (t - 1) / 2, 1 - t * t, t * (t + 1) / 2] for t in (u, v)]
    d = [[t - 0.5, -2 * t, t + 0.5] for t in (u, v)]
    order = [(0, 0), (2, 0), (2, 2), (0, 2), (1, 0), (2, 1), (1, 2), (0, 1), (1, 1)]
    return [n[0][i] * n[1][k] for i, k in order], [(d[0][i] * n[1][k], n[0][i] * d[1][k]) for i, k in order]


def _rules():
    """{VTK element type: (integration points, weights, shape functions, linear triangles for plots)}"""
    a, b, wa, wb = 0.445948490915965, 0.091576213509771, 0.223381589678011 / 2, 0.109951743655322 / 2
    triangle = [(a, a), (1 - 2 * a, a), (a, 1 - 2 * a), (b, b), (1 - 2 * b, b), (b, 1 - 2 * b)]
    g = [(-math.sqrt(0.6), 5 / 9), (0.0, 8 / 9), (math.sqrt(0.6), 5 / 9)]
    square = [((x, y), p * q) for x, p in g for y, q in g]
    return {
        22: (triangle, [wa] * 3 + [wb] * 3, _triangle, [(0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)]),
        28: ([p for p, _ in square], [w for _, w in square], _rectangle,
             [t for q in ((0, 4, 8, 7), (4, 1, 5, 8), (8, 5, 2, 6), (7, 8, 6, 3)) for t in (q[:3], (q[0], *q[2:]))]),
    }


def _points(a: dict[str, np.ndarray]) -> Points:
    xy = a["points"][:, :2]
    parts, cells = [], []
    for kind, (at, weights, shape, _) in _rules().items():
        mask = a["types"] == kind
        if not mask.any():
            continue
        n = np.array([shape(*p)[0] for p in at])
        dn = np.array([shape(*p)[1] for p in at], float)
        corner = a["connectivity"][a["offsets"][mask][:, None] - np.arange(n.shape[1], 0, -1)]
        p = xy[corner]
        jacobian = np.einsum("qck,ecj->eqkj", dn, p)  # d x_j / d u_k
        grad = np.einsum("eqik,qck->eqci", np.linalg.inv(jacobian), dn)
        parts.append((np.einsum("qc,ecj->eqj", n, p).reshape(-1, 2), np.repeat(a["geometryids"][mask], len(at)),
                      (np.abs(np.linalg.det(jacobian)) * weights).ravel()))
        cells.append((corner, n, grad))
    x = np.concatenate([q[0] for q in parts])
    body = np.zeros(len(xy), int)
    for (corner, n, _), q in zip(cells, parts):
        ids = q[1][:: len(n)]
        for number in np.unique(ids):  # ascending: conductors have larger numbers than core and air and win at shared nodes
            nodes = np.unique(corner[ids == number])
            body[nodes] = np.maximum(body[nodes], number)
    return Points(x[:, 0], x[:, 1], np.concatenate([q[1] for q in parts]), np.concatenate([q[2] for q in parts]), cells,
                  xy, body)


@dataclass
class SectionResult(TurnMatrix):
    """Part of the turn matrix that belongs to one section, with its fields."""

    points: Points | None = field(default=None, repr=False)
    a: np.ndarray | None = field(default=None, repr=False)  # nodal A per ampere in turn n, V s/m
    drive: np.ndarray | None = field(default=None, repr=False)  # V on turn m for 1 A in turn n
    check: float = 0.0


def evaluate(s: Section, files, mu_r: float, sigma: float, frequency: float) -> SectionResult:
    first = vtu.arrays(files[0])
    p = _points(first)
    n, w = len(files), 2 * math.pi * frequency
    nu = np.where(p.body == s.core, 1 / mu_r, np.where(p.body == s.back, 1 / RETURN_PERMEABILITY, 1.0)) / MU0
    owner = np.stack([p.body == b for b in s.bodies])  # (turns, points)
    depth = np.full(p.x.shape, s.length * 1e-3) if s.length else 2 * math.pi * p.x
    weight = p.weight * depth
    metal = owner.any(axis=0)
    a = []
    for f in files:
        d = vtu.arrays(f)
        a.append(d["potential re"] + 1j * d["potential im"] if w else d["potential"])
    a = np.array(a)
    # Elmer interpolates the source 1 V / l between the nodes; do the same.
    applied = 1 / depth if s.length else p.values(1 / (2 * math.pi * np.maximum(p.xy[:, 0], 1e-9)))
    e = np.stack([own * applied - 1j * w * p.values(x) for own, x in zip(owner, a)])[:, metal]
    b = np.stack([p.flux_density(x, ring=s.length is None) for x in a]).reshape(n, -1)
    xe, xb = e * np.sqrt(sigma * weight[metal]), b * np.repeat(np.sqrt(nu * weight), 2)
    if frequency == 0:
        current = np.diag(xe @ xe.T).real  # at 1 V
        unit = np.diag(1 / current)
        return SectionResult(0.0, unit, (unit @ (xb @ xb.T) @ unit).real, p, unit @ a, unit)
    y = xe @ xe.T + 1j * w * (xb @ xb.T)
    direct = (owner[:, metal] * (sigma * applied * weight)[metal]) @ e.T
    check = float(abs(y - direct).max() / abs(y).max())
    z = np.linalg.inv(y)
    z = 0.5 * (z + z.T)
    return SectionResult(frequency, z.real, z.imag / w, p, z @ a, z, check)


def solve_section(s: Section, frequencies, material, sigma: float, elmer_dir=None, keep=False):
    """Yield the result of every frequency; 0 is magnetostatics."""
    for f in frequencies:
        folder = s.folder / f"f_{f:.0f}Hz"
        mu_r = material.mu(f)
        write_case(s, folder, mu_r, sigma, f)
        files = runner.solve(folder, elmer_dir)
        yield evaluate(s, files, mu_r, sigma, f)
        if not keep:
            for x in files:
                x.unlink()


# --- backend of etk.run -----------------------------------------------------


@dataclass
class Elmer2DOptions:
    first: float | None = None  # element at the conductor surface, mm; None: skin depth / 4
    pictures: bool = True
    elmer: str | None = None


def check(design: Design, common: RunOptions, options: Elmer2DOptions) -> None:
    """Raise what would stop the run later."""
    if not supported(design):
        raise ValueError(UNSUPPORTED)
    for program in ("ElmerGrid", "ElmerSolver"):
        runner.find(program, options.elmer)


def solve(design: Design, folder, common: RunOptions, options: Elmer2DOptions, log=print) -> Result:
    a = design.analysis
    folder = Path(folder)
    material = library.load_core_material(a.core_material)
    sigma = library.coil_conductivity(a.coil_material)
    freqs = common.resolve_frequencies(design)
    turns, groups = rules.layout(design), a.all_groups()
    parts, names = circuit.branches(design, turns, groups), [g.name for g in groups]
    notes = [f"winding does not fit the core: {p}" for p in rules.fit_problems(design)]
    beyond = [f for f in freqs if f > material.frequency[-1]]
    if beyond:
        notes.append(f"the permeability of {material.name} is known up to {material.frequency[-1]:.3g} Hz; "
                     "its last value is used above that")
    for n in notes:
        log(f"note: {n}")
    thin = min(min(l.width, l.height) for l in design.winding.layers)
    first = options.first or thin / 8
    if freqs and not options.first:
        first = min(first, 1e3 / math.sqrt(math.pi * freqs[-1] * MU0 * sigma) / 4)
    sections = []
    for name in SECTIONS:
        if name == "end" and sections[0].length is None and sections[0].share > 0.999:
            break  # closed pot core
        s = build(design, name, folder / name, first)
        runner.convert_mesh(s.folder / "case.msh", options.elmer)
        log(f"{name} section: {s.nodes} nodes")
        sections.append(s)
    matrices, checks, split = [], {}, []
    # One section alone would have to stand for the whole turn.
    whole = 1.0
    if sections[0].length:
        whole = np.mean([rules.turn_length(design, t) for t in turns]) / sections[0].length
    runs = [solve_section(s, [0.0, *freqs], material, sigma, options.elmer) for s in sections]
    for results in zip(*runs):
        f = results[0].frequency
        m = circuit.TurnMatrix(f, sum(s.share * r.r for s, r in zip(sections, results)),
                               sum(s.share * r.l for s, r in zip(sections, results)))
        matrices.append(m)
        checks[f"{f:g} Hz"] = max(r.check for r in results)
        if checks[f"{f:g} Hz"] > 1e-6:
            raise runner.ElmerError(f"{f:g} Hz: two evaluations of the winding currents differ")
        z = circuit.equal_sharing(m.z if f else m.l, parts)
        l, r = (z.imag / (2 * math.pi * f), z.real) if f else (z, circuit.equal_sharing(m.r, parts))
        log(f"{f:g} Hz: " + ", ".join(f"L_{n} = {l[i, i]:.5g} H, R_{n} = {r[i, i]:.4g} ohm" for i, n in enumerate(names)))
        if len(parts) > 1:
            current = cuts.shorted(m, parts, len(turns))
            shares = {TITLES[s.name]: turn_loss(s, r, current, sigma) for s, r in zip(sections, results)}
            energy = {TITLES[s.name]: s.share * (current.conj() @ r.l @ current).real for s, r in zip(sections, results)}
            split.append(cuts.entry(f, shares, energy))
            split[-1]["window_section_only"] = {
                k: v for k, v in terminal_row(names, parts, results[0], whole).items() if k != "frequency_Hz"}
            cuts.save(folder / f"cuts_{f:.0f}Hz.npz",
                      {s.name: section_cut(s, r, current) for s, r in zip(sections, results)})
            if options.pictures:
                picture(list(zip(sections, results)), current, sigma,
                        f"{names[0]} 1 A peak, {names[1]} shorted, {'DC' if f == 0 else format_frequency(f)}",
                        folder / f"current_{f:.0f}Hz.png")
    details = {"model": {"sections": {s.name: s.nodes for s in sections}, "surface_element_mm": first},
               "current_check": checks, "inside_and_outside": split}
    return Result("elmer2d", design, [t.name for t in turns], names, parts, matrices, notes, details)


def turn_loss(s: Section, r: SectionResult, currents, sigma: float) -> np.ndarray:
    """2 x loss of every turn in this section, W, for given peak currents."""
    p, w = r.points, 2 * math.pi * r.frequency
    v, a = r.drive @ currents, currents @ r.a
    applied = (np.full(p.x.shape, 1 / (s.length * 1e-3)) if s.length
               else p.values(1 / (2 * math.pi * np.maximum(p.xy[:, 0], 1e-9))))
    depth = s.length * 1e-3 if s.length else 2 * math.pi * p.x
    induced, out = 1j * w * p.values(a), []
    for k, b in enumerate(s.bodies):
        on = p.body == b
        e = v[k] * applied[on] - induced[on]
        out.append(s.share * sigma * float((np.abs(e) ** 2 * (p.weight * depth)[on]).sum()))
    return np.array(out)


def terminal_row(names, parts, m: circuit.TurnMatrix, factor: float) -> dict:
    """Terminal quantities of ``factor`` times one section."""
    scaled = circuit.TurnMatrix(m.frequency, factor * m.r, factor * m.l)
    return terminal_table(Result("", None, [], names, parts, [scaled]))[0]


def section_cut(s: Section, r: SectionResult, currents) -> cuts.Cut:
    """|B| of the section, one value per element."""
    b = np.linalg.norm(r.points.flux_density(currents @ r.a, ring=s.length is None), axis=1)
    points, kind, value, at = [], [], [], 0
    for corner, n, _ in r.points.cells:
        many = len(corner) * len(n)
        mean, body = b[at:at + many].reshape(-1, len(n)).mean(axis=1), r.points.body[at:at + many:len(n)]
        at += many
        corners = [(0, 1, 2)] if n.shape[1] == 6 else [(0, 1, 2), (0, 2, 3)]
        for t in corners:
            points.append(r.points.xy[corner[:, t]] * 1e3 - [s.leg, 0])
            value.append(mean)
            kind.append(np.where(body == s.air, cuts.AIR, np.where(np.isin(body, s.bodies), cuts.CONDUCTOR, cuts.CORE)))
    return cuts.Cut(np.concatenate(points), np.concatenate(kind), np.concatenate(value))


def picture(results, currents, sigma: float, title: str, path) -> None:
    """|J| in the conductors and flux lines of both sections."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.tri import Triangulation

    fig, axes = plt.subplots(len(results), 1, figsize=(9, 5.6), layout="constrained")
    axes = np.atleast_1d(axes)
    drawn, top = [], 0.0
    for ax, (s, r) in zip(axes, results):
        w = 2 * math.pi * r.frequency
        a, v = currents @ r.a, r.drive @ currents
        triangles = []
        for corner, n, _ in r.points.cells:
            split = _rules()[22 if n.shape[1] == 6 else 28][3]
            triangles += [corner[:, t] for t in split]
        triangles = np.concatenate(triangles)
        xy = r.points.xy * 1e3
        depth = s.length * 1e-3 if s.length else 2 * math.pi * np.maximum(r.points.xy[:, 0], 1e-9)
        flux = np.real(a) * depth  # Wb, constant along a flux line
        body = r.points.node_body
        level = np.zeros(len(xy))
        for k, b in enumerate(s.bodies):
            on = body == b
            level[on] = np.abs(sigma * ((v[k] / depth if np.isscalar(depth) else v[k] / depth[on]) - 1j * w * a[on])) * 1e-6
        metal = np.isin(body[triangles], s.bodies).all(axis=1)
        frame = xy[np.isin(body, s.bodies)]
        lo, hi = frame.min(axis=0) - 0.6, frame.max(axis=0) + 0.6
        drawn.append((ax, Triangulation(xy[:, 0], xy[:, 1], triangles[metal]), level))
        # The densest spots are single corners; the scale ignores them.
        top = max(top, float(np.percentile(level[np.isin(body, s.bodies)], 99)))
        near = ((xy[triangles] > lo - 2) & (xy[triangles] < hi + 2)).all(axis=(1, 2))
        seen = flux[np.unique(triangles[near])]
        ax.tricontour(Triangulation(xy[:, 0], xy[:, 1], triangles[near]), flux,
                      levels=np.linspace(seen.min(), seen.max(), 26)[1:-1], colors="0.55", linewidths=0.5)
        ax.set(xlim=(lo[0], hi[0]), ylim=(lo[1], hi[1]), aspect="equal", ylabel="z, mm",
               title=TITLES[s.name])
        ax.title.set_fontsize(10)
    axes[-1].set_xlabel("x, mm")
    for ax, triangulation, level in drawn:
        image = ax.tripcolor(triangulation, level, shading="gouraud", cmap="turbo", vmin=0, vmax=top, zorder=2)
    fig.colorbar(image, ax=list(axes), label="|J|, A/mm²", shrink=0.8)
    fig.suptitle(title, fontsize=11)
    fig.savefig(path, dpi=160)
    plt.close(fig)
