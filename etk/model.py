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
"""Design description: the data that the original three GUI panels collected.

All lengths are stored in millimetres, whatever the unit of the input file.
"""

from __future__ import annotations

from dataclasses import dataclass, field

INCH = 25.4


@dataclass
class Layer:
    """One winding layer.

    ``width`` is radial and ``height`` axial.  For a round conductor both are
    the diameter and ``segments`` is the number of sides of its polygon.
    """

    width: float
    height: float
    turns: int
    insulation: float = 0.0
    segments: int | None = None

    @property
    def is_round(self) -> bool:
        return self.segments is not None


@dataclass
class Winding:
    arrangement: str  # "topdown" or "concentric"
    layers: list[Layer]
    top_margin: float = 0.0
    side_margin: float = 0.0
    layer_spacing: float = 0.0
    bobbin_thickness: float = 0.0
    draw_bobbin: bool = False


@dataclass
class Group:
    """Layers connected in series, split into ``branches`` parallel branches."""

    name: str
    layers: list[int]  # 1-based layer numbers
    branches: int = 1


@dataclass
class Sweep:
    """``scale`` "linear": ``count`` points in total; "log": points per decade."""

    scale: str
    start: float
    stop: float
    count: int

    def frequencies(self) -> list[float]:
        import numpy as np

        if self.scale == "linear":
            return [float(f) for f in np.linspace(self.start, self.stop, self.count)]
        decades = np.log10(self.stop / self.start)
        n = max(int(round(decades * self.count)), 1) + 1
        return [float(f) for f in np.logspace(np.log10(self.start), np.log10(self.stop), n)]


@dataclass
class Analysis:
    core_material: str
    coil_material: str
    primary: list[int]
    secondary: list[int]
    groups: list[Group] = field(default_factory=list)
    frequency: float = 100e3
    sweep: Sweep | None = None
    max_passes: int = 5
    percent_error: float = 1.0

    def all_groups(self) -> list[Group]:
        """User groups plus one single-layer group per layer left ungrouped."""
        used = {n for g in self.groups for n in g.layers}
        rest = [Group(f"Primary{n}", [n]) for n in self.primary if n not in used]
        rest += [Group(f"Secondary{n}", [n]) for n in self.secondary if n not in used]
        return list(self.groups) + rest


@dataclass
class Design:
    core_type: str
    dims: list[float]  # D1..D8, mm
    supplier: str = ""
    segment_angle: float = 15.0
    gap_location: int = 0  # 0 none, 1 centre leg, 2 side legs, 3 both
    gap: float = 0.0
    winding: Winding | None = None
    analysis: Analysis | None = None

    def d(self, i: int) -> float:
        """Dimension D<i> of the data sheet drawing (1-based)."""
        return self.dims[i - 1]
