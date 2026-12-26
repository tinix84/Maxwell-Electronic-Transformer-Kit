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
"""Geometry rules of the kit that do not depend on the solver.

Core dimension checks, the winding window of each core shape, the position of
every turn, and the check that the winding fits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .library import core_dim_count
from .model import Design


@dataclass
class Window:
    """Winding window as the winding layout needs it."""

    leg: str  # "rect" or "round"
    leg_x: float  # leg size in x (diameter for a round leg)
    leg_y: float
    y0: float  # y position of the leg axis
    z_max: float  # half height of the window, air gap included
    r_outer: float  # x distance from leg axis to the outer wall of the window
    slot_width: float
    slot_height: float  # nominal, without air gap (the kit's fit check uses this)


def window(design: Design) -> Window:
    d, t = design.d, design.core_type
    opened = design.gap / 2 if design.gap_location == 3 else 0.0
    width = (d(2) - d(3)) / 2
    if t in ("E", "EFD"):
        ly, y0 = (d(6), 0.0) if t == "E" else (d(7), -d(6) / 2 - d(8) + d(7) / 2)
        return Window("rect", d(3), ly, y0, d(5) + opened, d(2) / 2, width, 2 * d(5))
    if t == "EI":
        return Window("rect", d(3), d(6), 0.0, d(5) / 2 + opened, d(2) / 2, width, d(5))
    if t in ("U", "UI"):
        leg, h = (d(1) - d(2)) / 2, d(4) * (2 if t == "U" else 1)
        return Window("rect", leg, d(5), 0.0, h / 2 + opened, leg / 2 + d(2), d(2), h)
    y0 = d(6) / 2 - d(7) if t == "EP" else 0.0
    h = d(5) * (1 if t in ("EP", "P", "PT", "PQ", "RM") else 2)
    return Window("round", d(3), d(3), y0, h / 2 + opened, d(2) / 2, width, h)


def check_dimensions(design: Design) -> None:
    """Reject dimension sets that cannot form the core (the kit's rules)."""
    t, d = design.core_type, design.d
    n = core_dim_count()[t]
    if len(design.dims) != n:
        raise ValueError(f"{t} core: expected {n} dimensions, got {len(design.dims)}")
    may_be_zero = {"E": (7, 8), "EI": (7,), "EFD": (8,), "ER": (7,), "P": (6,), "PH": (6,),
                   "PT": (6, 7), "RM": (6,)}.get(t, ())
    rules = []
    for i in range(1, n + 1):
        # EFD: D8 is an offset and its sign only tells the direction.
        if not (t == "EFD" and i == 8):
            rules.append((d(i) > 0 or (d(i) == 0 and i in may_be_zero), f"D{i} must be positive"))
    rules.append((d(1) > d(2), "D1 must exceed D2"))
    if t in ("U", "UI"):
        rules.append((d(3) > d(4), "D3 must exceed D4"))
    else:
        rules += [(d(2) > d(3), "D2 must exceed D3"), (d(4) > d(5), "D4 must exceed D5")]
    if t in ("P", "PH", "PT", "RM"):
        rules.append((d(3) > d(6), "D3 must exceed the centre hole D6"))
    if t in ("P", "PH", "PT"):
        rules.append((d(3) < d(8) < d(2), "D8 must lie between D3 and D2"))
    if t == "PQ":
        rules += [(d(3) > d(7), "D3 must exceed D7"), (d(3) < d(6) < d(1), "D6 must lie between D3 and D1")]
    if t == "EP":
        rules.append((d(6) > d(7), "D6 must exceed D7"))
    if t == "EQ":
        rules.append((d(6) >= d(3), "D6 must not be smaller than D3"))
    if t == "ER" and d(7) > 0:
        chord2 = d(2) ** 2 - d(6) ** 2
        rules.append((d(2) > d(7) and (chord2 <= 0 or d(7) >= math.sqrt(chord2)), "D7 does not match D2 and D6"))
    for ok, message in rules:
        if not ok:
            raise ValueError(f"{t} core: {message} (dimensions {design.dims})")


@dataclass
class Turn:
    layer: int  # 1-based
    index: int  # 1-based within the layer
    offset: float  # distance from the leg surface to the conductor centre
    z: float  # height of the conductor centre
    width: float
    height: float
    segments: int | None

    @property
    def name(self) -> str:
        return f"Layer{self.layer}_{self.index}"


def layout(design: Design) -> list[Turn]:
    """Position of every turn, in the kit's order (layer by layer)."""
    w, win = design.winding, window(design)
    if w is None:
        return []
    turns = []
    if w.arrangement == "topdown":
        depth = w.top_margin + w.bobbin_thickness
        for n, l in enumerate(w.layers, 1):
            z = win.z_max - depth - l.insulation - l.height / 2
            for m in range(l.turns):
                offset = w.side_margin + w.bobbin_thickness + (m + 0.5) * (l.width + 2 * l.insulation)
                turns.append(Turn(n, m + 1, offset, z, l.width, l.height, l.segments))
            depth += w.layer_spacing + l.height + 2 * l.insulation
    else:
        radial = w.side_margin + w.bobbin_thickness
        for n, l in enumerate(w.layers, 1):
            offset = radial + l.insulation + l.width / 2
            for m in range(l.turns):
                z = win.z_max - w.top_margin - w.bobbin_thickness - (m + 0.5) * (l.height + 2 * l.insulation)
                turns.append(Turn(n, m + 1, offset, z, l.width, l.height, l.segments))
            radial += w.layer_spacing + l.width + 2 * l.insulation
    return turns


def turn_length(design: Design, t: Turn) -> float:
    """Length of the middle of the conductor, mm."""
    win = window(design)
    around = math.pi * win.leg_x if win.leg == "round" else 2 * (win.leg_x + win.leg_y)
    return around + 2 * math.pi * t.offset


def fit_problems(design: Design) -> list[str]:
    """The kit's check that the winding fits the window (empty list: it fits)."""
    w, win = design.winding, window(design)
    if w is None:
        return []
    axial = 2 * (w.top_margin + w.bobbin_thickness)
    radial = 2 * w.side_margin + w.bobbin_thickness
    spacing = (len(w.layers) - 1) * w.layer_spacing
    heights = [l.height + 2 * l.insulation for l in w.layers]
    widths = [l.width + 2 * l.insulation for l in w.layers]
    if w.arrangement == "topdown":
        need_h = axial + spacing + sum(heights)
        need_w = radial + max(x * l.turns for x, l in zip(widths, w.layers))
    else:
        need_h = axial + max(x * l.turns for x, l in zip(heights, w.layers))
        need_w = radial + spacing + sum(widths)
    out = []
    if need_h > win.slot_height + 1e-9:
        out.append(f"winding needs {need_h:.3f} mm of height, the window has {win.slot_height:.3f} mm")
    if need_w > win.slot_width + 1e-9:
        out.append(f"winding needs {need_w:.3f} mm of width, the window has {win.slot_width:.3f} mm")
    return out
