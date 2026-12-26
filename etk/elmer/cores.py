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
"""The 15 ferrite core shapes, built with the gmsh OpenCASCADE kernel.

Coordinates follow the kit: the winding axis is z, the winding window is
centred on z = 0 and the wound leg sits on the axis (EFD and EP shift it in y).
Curved faces are polygonal with the kit's segmentation angle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import gmsh

from ..library import core_dim_count
from ..model import Design
from ..rules import check_dimensions, window

# Cores with a round leg in the middle.
ROUND = ("RM", "PQ", "P", "PH", "ETD", "EC", "EQ", "ER")

# Mirror planes that contain the winding axis.  "quarter": x = 0 and y = 0;
# "half_x": only x = 0 (model keeps x >= 0); "half_y": only y = 0.
SYMMETRY = {t: "quarter" for t in core_dim_count()} | {
    "EFD": "half_x", "EP": "half_x", "U": "half_y", "UI": "half_y",
}


# Signs of (x, y) that map the sector onto each part of the complete model.
MIRRORS = {
    "quarter": ((1, 1), (-1, 1), (1, -1), (-1, -1)),
    "half_x": ((1, 1), (-1, 1)),
    "half_y": ((1, 1), (1, -1)),
}


# --- primitives -----------------------------------------------------------

def _box(x, y, z, dx, dy, dz):
    if dx < 0:
        x, dx = x + dx, -dx
    return (3, gmsh.model.occ.addBox(x, y, z, dx, dy, dz))


def _prism(points, z, dz):
    occ = gmsh.model.occ
    p = [occ.addPoint(x, y, z) for x, y in points]
    lines = [occ.addLine(p[i], p[(i + 1) % len(p)]) for i in range(len(p))]
    face = occ.addPlaneSurface([occ.addCurveLoop(lines)])
    return next(e for e in occ.extrude([(2, face)], 0, 0, dz) if e[0] == 3)


def polygon_sides(segment_angle: float) -> int:
    """Sides of a full circle; a multiple of 4 keeps the mirror planes exact."""
    return 4 * max(int(round(90 / segment_angle)), 2)


def _cylinder(diameter, z, dz, n, y0=0.0):
    r = diameter / 2
    pts = [(-r * math.cos(2 * math.pi * i / n), y0 - r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    return _prism(pts, z, dz)


def _cut(a, tools):
    return gmsh.model.occ.cut([a] if isinstance(a, tuple) else a, tools)[0]


def _fuse(parts):
    return gmsh.model.occ.fuse(parts[:1], parts[1:])[0]


def _mirror_z(parts):
    occ = gmsh.model.occ
    copy = occ.copy(parts)
    occ.mirror(copy, 0, 0, 1, 0)
    return copy


def _fillet(parts, radius, axis, positions):
    """Round the straight edges parallel to ``axis`` that pass through ``positions``."""
    if radius <= 0:
        return parts
    occ = gmsh.model.occ
    occ.synchronize()
    edges = []
    for _, tag in gmsh.model.getBoundary(parts, combined=False, oriented=False, recursive=False):
        for _, c in gmsh.model.getBoundary([(2, tag)], oriented=False):
            b = gmsh.model.getBoundingBox(1, c)
            lo, hi = b[:3], b[3:]
            others = [k for k in range(3) if k != axis]
            for pos in positions:
                if hi[axis] - lo[axis] > 1e-3 and all(
                    abs(lo[k] - pos[k]) < 1e-4 and abs(hi[k] - pos[k]) < 1e-4 for k in others
                ):
                    edges.append(c)
    edges = sorted(set(edges))
    if len(edges) != len(positions):
        raise RuntimeError(f"fillet: found {len(edges)} edges, expected {len(positions)}")
    return occ.fillet([t for _, t in parts], edges, [radius])


# --- shapes ---------------------------------------------------------------

def _gaps(design: Design, single_sided: bool):
    """(centre leg cut, side leg cut, half opening) of one core half."""
    g, where = design.gap, design.gap_location
    trimmed = g if single_sided else g / 2
    return (trimmed if where == 1 else 0.0, trimmed if where == 2 else 0.0, g / 2 if where == 3 else 0.0)


def _e_half(design, gc, gs, t):
    d = design.d
    side = (d(1) - d(2)) / 2
    if design.core_type == "EFD":
        ly, y = d(7), -d(6) / 2 - d(8)
    else:
        ly, y = d(6), -d(6) / 2
    z = -d(4) - t
    return _fuse([
        _box(-d(1) / 2, -d(6) / 2, z, d(1), d(6), d(4) - d(5)),
        _box(-d(1) / 2, -d(6) / 2, z, side, d(6), d(4) - gs),
        _box(d(1) / 2 - side, -d(6) / 2, z, side, d(6), d(4) - gs),
        _box(-d(3) / 2, y, z, d(3), ly, d(4) - gc),
    ])


def _round_leg_half(design, gc, gs, t, n):
    """EC, EP, EQ, ER, ETD: a block with a round pocket and a round leg."""
    d, kind = design.d, design.core_type
    h, s = (d(4) / 2, d(5) / 2) if kind == "EP" else (d(4), d(5))
    y0 = d(6) / 2 - d(7) if kind == "EP" else 0.0
    block = _box(-d(1) / 2, -d(6) / 2, -h - t, d(1), d(6), h - gs)
    pocket = [_cylinder(d(2), -s - t, s, n, y0)]
    if kind == "EP":
        pocket.append(_box(-d(2) / 2, y0, -s - t, d(2), d(7), s))
    if kind == "ER" and d(7) > 0:
        pocket.append(_box(-d(7) / 2, -d(6) / 2, -s - t, d(7), d(6), s))
    body = _cut(block, pocket)
    return _fuse(body + [_cylinder(d(3), -s - t, s - gc, n, y0)])


def _pot_half(design, gc, gs, t, n, slots=True):
    """P, PH, PT: a cylinder with an annular pocket, a centre hole and slots."""
    d = design.d
    h, s = (d(4), d(5)) if design.core_type == "PH" else (d(4) / 2, d(5) / 2)
    body = _cut(_cylinder(d(1), -h - t, h - gs, n), [_cylinder(d(2), -s - t, s, n)])
    body = _fuse(body + [_cylinder(d(3), -s - t, s - gc, n)])
    if d(6) > 0:
        body = _cut(body, [_cylinder(d(6), -h - t, h, n)])
    if slots and d(7) > 0:
        body = _cut(body, _side_slots(d(1), d(8), d(7), -h - t, h))
    return body


def _side_slots(d_outer, d_inner, width, z, dz):
    depth = (d_outer - d_inner) / 2
    return [_box(-d_outer / 2, -width / 2, z, depth, width, dz), _box(d_outer / 2, -width / 2, z, -depth, width, dz)]


def _pq_half(design, gc, gs, t, n):
    d = design.d
    h, s = d(4) / 2, d(5) / 2
    chord = math.sqrt((d(3) / 2) ** 2 - (d(7) / 2) ** 2)
    parts = []
    for sx in (-1, 1):
        parts.append(_box(sx * d(1) / 2, -d(8) / 2, -h - t, -sx * (d(1) - d(6)) / 2, d(8), h - gs))
        wing = [(sx * d(6) / 2, -0.4 * d(8)), (sx * d(6) / 2, 0.4 * d(8)), (sx * d(7) / 2, chord), (sx * d(7) / 2, -chord)]
        parts.append(_prism(wing, -h - t, h - gs))
    body = _cut(parts, [_cylinder(d(2), -s - t, s, n)])
    return _fuse(body + [_cylinder(d(3), -h - t, h - gc, n)])


def _rm_half(design, gc, gs, t, n):
    d = design.d
    h, s = d(4) / 2, d(5) / 2
    a, b, c, e = d(1) / 2, d(7) / math.sqrt(2) / 2, d(8) / 2, d(7) / math.sqrt(2) - d(1) / 2
    outline = [(-a, e), (-b, b), (-c, c), (c, c), (b, b), (a, e), (a, -e), (b, -b), (c, -c), (-c, -c), (-b, -b), (-a, -e)]
    body = _cut(_prism(outline, -h - t, h - gs), [_cylinder(d(2), -s - t, s, n)])
    body = _fuse(body + [_cylinder(d(3), -s - t, s - gc, n)])
    if d(6) > 0:
        body = _cut(body, [_cylinder(d(6), -h - t, h, n)])
    return body


def _u_half(design, gc, gs, t):
    """U: the wound leg is on the axis, the return leg at +x."""
    d = design.d
    leg = (d(1) - d(2)) / 2
    top = d(4) / 2 if design.core_type == "UI" else 0.0  # z of the pole faces
    z = top - t
    body = _box(-leg / 2, -d(5) / 2, z - d(3), d(1), d(5), d(3))
    tools = [_box(leg / 2, -d(5) / 2, z - d(4), d(2), d(5), d(4))]
    if gc > 0:
        tools.append(_box(-leg / 2, -d(5) / 2, top - gc, leg, d(5), gc))
    if gs > 0:
        tools.append(_box(leg / 2 + d(2), -d(5) / 2, top - gs, leg, d(5), gs))
    return _cut(body, tools)


def build(design: Design, fillets: bool = True) -> list[tuple[int, int]]:
    """Create the complete core in the current gmsh model; return its volumes."""
    check_dimensions(design)
    kind, d = design.core_type, design.d
    n = polygon_sides(design.segment_angle)
    gc, gs, t = _gaps(design, kind in ("EI", "UI"))
    occ = gmsh.model.occ

    if kind in ("E", "EFD"):
        half = _e_half(design, gc, gs, t)
        if kind == "E" and fillets:
            half = _fillet(half, d(7), 1, [(sx * d(1) / 2, 0, -d(4) - t) for sx in (-1, 1)])
            half = _fillet(half, d(8), 1, [(sx * d(2) / 2, 0, -d(5) - t) for sx in (-1, 1)])
    elif kind == "EI":
        half = _e_half(design, gc, gs, t)
        bar = [_box(-d(1) / 2, -d(6) / 2, t, d(1), d(6), d(8))]
        if fillets:
            corners = [(sx * d(1) / 2, sy * d(6) / 2, 0) for sx in (-1, 1) for sy in (-1, 1)]
            half, bar = _fillet(half, d(7), 2, corners), _fillet(bar, d(7), 2, corners)
        parts = half + bar
        occ.translate(parts, 0, 0, d(5) / 2)
        return parts
    elif kind == "UI":
        leg = (d(1) - d(2)) / 2
        bar = _box(-leg / 2 + (d(1) - d(6)) / 2, -d(7) / 2, d(4) / 2 + t, d(6), d(7), d(8))
        return _u_half(design, gc, gs, t) + [bar]
    elif kind == "U":
        half = _u_half(design, gc, gs, t)
    elif kind in ("P", "PH"):
        half = _pot_half(design, gc, gs, t, n)
    elif kind == "PT":
        top = _mirror_z(_pot_half(design, gc, gs, t, n, slots=False))
        h = d(4) / 2
        top = _cut(top, _side_slots(d(1), d(8), d(1), t, h))
        return _pot_half(design, gc, gs, t, n) + top
    elif kind == "PQ":
        half = _pq_half(design, gc, gs, t, n)
    elif kind == "RM":
        half = _rm_half(design, gc, gs, t, n)
    else:
        half = _round_leg_half(design, gc, gs, t, n)
    return half + _mirror_z(half)


# --- slices, for the 2-D model -------------------------------------------


@dataclass
class RoundCore:
    """Rings with the same cross-sections as the core (all in mm)."""

    hole: float
    leg: float
    wall_in: float
    wall_out: float
    open_yoke: float  # radius of the yoke where there is no outer leg
    share: float  # of the circumference with an outer leg


def round_core(design: Design) -> RoundCore:
    """Measure the core that the 3-D model uses."""
    win, d = window(design), design.d
    half = d(4) / 2 if design.core_type in ("P", "RM", "PQ") else d(4)
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("slices")
    try:
        occ = gmsh.model.occ
        core = build(design)

        def cut(dim, tag):
            parts, _ = occ.intersect([(dim, tag)], core, removeObject=True, removeTool=False)
            return sum(occ.getMass(*p) for p in parts)

        big, side, yoke = 2 * max(design.dims), 0.75 * win.z_max, (win.z_max + half + design.gap / 2) / 2
        if design.gap_location != 3:
            yoke = (win.z_max + half) / 2
        area = cut(2, occ.addDisk(0, 0, side, big, big))
        leg = cut(2, occ.addDisk(0, 0, side, (win.leg_x / 2 + win.r_outer) / 2, (win.leg_x / 2 + win.r_outer) / 2))
        plate = cut(2, occ.addDisk(0, 0, yoke, big, big))
        ring = 1.02 * win.r_outer
        share = cut(1, occ.addCircle(0, 0, side, ring)) / (2 * math.pi * ring)
        hole = d(6) / 2 if design.core_type in ("P", "PH", "RM") else 0.0
        wall_out = math.sqrt(win.r_outer**2 + (area - leg) / (math.pi * share))
        rest = plate - share * math.pi * (wall_out**2 - hole**2)
        inner = math.sqrt(leg / math.pi + hole**2)
        open_yoke = inner if share > 0.999 else math.sqrt(max(rest / (math.pi * (1 - share)) + hole**2, inner**2))
        return RoundCore(hole, inner, win.r_outer, wall_out, open_yoke, share)
    finally:
        gmsh.model.remove()
        if started:
            gmsh.finalize()
