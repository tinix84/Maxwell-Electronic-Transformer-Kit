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
"""Solids of turns and bobbin.

Every turn is a closed ring in the kit.  Here only the part inside the
symmetry sector is built, so a turn has a start face and an end face on the
mirror planes.  Those two faces are its electrodes.
"""

from __future__ import annotations

import math

import gmsh

from ..model import Design
from ..rules import Turn, Window, layout, window
from .cores import MIRRORS, SYMMETRY, polygon_sides


def _stations(win: Window, symmetry: str, n: int):
    """Cross-section planes along the turn, from the start to the end electrode.

    Each station is (cx, cy, ux, uy): a point of the conductor at distance r
    from the leg surface lies at (cx, cy) + r * (ux, uy).
    """
    if win.leg == "round":
        hx = hy = 0.0
        base = win.leg_x / 2
    else:
        hx, hy, base = win.leg_x / 2, win.leg_y / 2, 0.0
    start, stop = {"quarter": (0, 90), "half_x": (-90, 90), "half_y": (0, 180)}[symmetry]
    step = 360 / n
    out = []

    def add(cx, cy, deg):
        ux, uy = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        out.append((cx + base * ux, win.y0 + cy + base * uy, ux, uy))

    def corner(quadrant):  # 0: 0..90 deg, 1: 90..180, -1: -90..0
        return {0: (hx, hy), 1: (-hx, hy), -1: (hx, -hy)}[quadrant]

    first = {"quarter": (hx, 0.0), "half_x": (0.0, -hy), "half_y": (hx, 0.0)}[symmetry]
    last = {"quarter": (0.0, hy), "half_x": (0.0, hy), "half_y": (-hx, 0.0)}[symmetry]
    if win.leg == "rect":
        add(*first, start)
    for q in range(start // 90, stop // 90):
        for k in range(int(round(90 / step)) + 1):
            if win.leg == "round" and k == 0 and q != start // 90:
                continue  # same plane as the end of the previous quadrant
            add(*corner(q), q * 90 + k * step)
    if win.leg == "rect":
        add(*last, stop)
    return out


def _loft(profile, stations):
    """Solid swept through the stations.  profile: [(r, z), ...], a closed polygon.

    All side faces are planar because corresponding edges of two stations are
    parallel.
    """
    occ = gmsh.model.occ
    k, n = len(profile), len(stations)
    pts = [[occ.addPoint(cx + r * ux, cy + r * uy, z) for r, z in profile] for cx, cy, ux, uy in stations]
    ring = [[occ.addLine(p[i], p[(i + 1) % k]) for i in range(k)] for p in pts]
    along = [[occ.addLine(pts[s][i], pts[s + 1][i]) for i in range(k)] for s in range(n - 1)]
    caps = [occ.addPlaneSurface([occ.addCurveLoop(ring[s])]) for s in (0, n - 1)]
    sides = []
    for s in range(n - 1):
        for i in range(k):
            j = (i + 1) % k
            loop = occ.addCurveLoop([ring[s][i], along[s][j], -ring[s + 1][i], -along[s][i]])
            sides.append(occ.addPlaneSurface([loop]))
    volume = occ.addVolume([occ.addSurfaceLoop(caps + sides, sewing=True)])
    return (3, volume)


def _graded(length: float, first: float | None, ratio: float) -> list[float]:
    """Cuts across ``length``: strips of width ``first`` at both ends, growing inwards."""
    if not first or length <= 1.5 * first:
        return [0.0, length]
    if length <= 2.5 * first:
        return [0.0, length / 2, length]
    left, step = [0.0, first], first * ratio
    while left[-1] + 1.25 * step < 0.5 * length:
        left.append(left[-1] + step)
        step *= ratio
    return left + [length - x for x in reversed(left)]


def _outline(turn: Turn, equal_area: bool):
    """Cross-section polygon relative to the conductor centre: [(r, z), ...]."""
    if turn.segments is None:
        w, h = turn.width / 2, turn.height / 2
        return [(-w, -h), (w, -h), (w, h), (-w, h)]
    n, r = turn.segments, turn.width / 2
    if equal_area:
        r *= math.sqrt(math.pi / (n / 2 * math.sin(2 * math.pi / n)))
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _cells(turn: Turn, equal_area: bool, strip: float | None, ratio: float, sheets: int = 1):
    """Polygons that tile the cross-section, finer towards the conductor surface."""
    outline = _outline(turn, equal_area)
    if turn.segments is None and sheets > 1:
        # Equal sheets across the thin side only.
        w, h = turn.width / 2, turn.height / 2
        cuts = [2 * k / sheets - 1 for k in range(sheets + 1)]
        flat = turn.width >= turn.height
        cells = [[(-w, a * h), (w, a * h), (w, b * h), (-w, b * h)] if flat else
                 [(a * w, -h), (b * w, -h), (b * w, h), (a * w, h)] for a, b in zip(cuts, cuts[1:])]
    elif turn.segments is None:
        xs = [x - turn.width / 2 for x in _graded(turn.width, strip, ratio)]
        zs = [z - turn.height / 2 for z in _graded(turn.height, strip, ratio)]
        cells = [[(a, c), (b, c), (b, d), (a, d)] for a, b in zip(xs, xs[1:]) for c, d in zip(zs, zs[1:])]
    else:
        # Rings of trapezoids around an inner polygon.
        depth = [x for x in _graded(turn.width, strip, ratio) if x < 0.499 * turn.width]
        rings = [[(x * (1 - 2 * s / turn.width), z * (1 - 2 * s / turn.width)) for x, z in outline] for s in depth]
        cells = [rings[-1]]
        for outer, inner in zip(rings, rings[1:]):
            for i in range(len(outer)):
                j = (i + 1) % len(outer)
                cells.append([inner[i], outer[i], outer[j], inner[j]])
    return [[(turn.offset + x, turn.z + z) for x, z in c] for c in cells]


def conductor_area(turn: Turn, equal_area: bool = False) -> float:
    """Cross-section of the modelled conductor, mm2."""
    p = _outline(turn, equal_area)
    return 0.5 * abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1])))


def mean_turn_length(design: Design, turn: Turn) -> float:
    """Length of the full turn along the conductor centre, mm."""
    sym = SYMMETRY[design.core_type]
    st = _stations(window(design), sym, polygon_sides(design.segment_angle))
    pts = [(cx + turn.offset * ux, cy + turn.offset * uy) for cx, cy, ux, uy in st]
    return len(MIRRORS[sym]) * sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def build_turns(design: Design, equal_area: bool = False, strip: float | None = None, ratio: float = 3.0,
                sheets: int = 1):
    """[(turn, volumes)] of the symmetry sector.

    With ``strip`` (mm) the cross-section is tiled into strips that start with
    this width at the surface and grow by ``ratio`` inwards.  The mesh then
    resolves skin and edge effects, while its elements stay long in the
    direction of the current, where the field hardly changes.  ``sheets`` splits a
    flat conductor across its thin side only, which meshes more easily.
    """
    win = window(design)
    st = _stations(win, SYMMETRY[design.core_type], polygon_sides(design.segment_angle))
    out = []
    for turn in layout(design):
        if turn.segments is not None and equal_area:
            grown = max(x for x, _ in _outline(turn, True))
            free = turn.width / 2 + design.winding.layers[turn.layer - 1].insulation
            if grown > free + 1e-9:
                raise ValueError(f"layer {turn.layer}: the equal-area polygon is larger than wire plus insulation")
        out.append((turn, [_loft(c, st) for c in _cells(turn, equal_area, strip, ratio, sheets)]))
    return out


def build_bobbin(design: Design):
    """Tube with two flanges around the leg, or None."""
    w, win = design.winding, window(design)
    if w is None or not w.draw_bobbin or w.bobbin_thickness <= 0:
        return None
    t = w.bobbin_thickness
    h = win.z_max - w.top_margin
    a = w.side_margin
    b = win.r_outer - win.leg_x / 2 - w.side_margin
    profile = [(a, -h), (b, -h), (b, -h + t), (a + t, -h + t), (a + t, h - t), (b, h - t), (b, h), (a, h)]
    st = _stations(win, SYMMETRY[design.core_type], polygon_sides(design.segment_angle))
    return _loft(profile, st)
