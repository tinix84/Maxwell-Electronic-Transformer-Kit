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
"""Read and write the kit's ``*_parameters.tab`` files.

The format is positional: one record per line, tab-separated fields, then a
``%`` comment.  Files written by the Maxwell toolkit load unchanged.
"""

from __future__ import annotations

import re
from pathlib import Path

from .library import core_dim_count
from .model import INCH, Analysis, Design, Group, Layer, Sweep, Winding

_UNIT = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6}
_FREQ = re.compile(r"^\s*([0-9.eE+-]+?)\s*(Hz|kHz|MHz)\s*$")


class TabError(ValueError):
    """The .tab file does not follow the kit's format."""


def parse_frequency(text: str) -> float:
    m = _FREQ.match(text)
    if not m:
        raise TabError(f"frequency '{text}' needs a number and a unit (Hz, kHz or MHz)")
    return float(m.group(1)) * _UNIT[m.group(2)]


def format_frequency(hz: float) -> str:
    for unit in ("MHz", "kHz"):
        if hz >= _UNIT[unit]:
            return f"{hz / _UNIT[unit]:.12g}{unit}"
    return f"{hz:.12g}Hz"


class _Records:
    def __init__(self, text: str):
        self._rows = [r for r in text.replace("\r", "").split("\n") if r.strip()]
        self._i = 0

    def next(self, what: str, minimum: int = 1) -> list[str]:
        if self._i >= len(self._rows):
            raise TabError(f"file ends before '{what}'")
        fields = []
        for f in self._rows[self._i].split("\t"):
            if f.lstrip().startswith("%"):
                break
            if f.strip():
                fields.append(f.strip())
        self._i += 1
        if len(fields) < minimum:
            raise TabError(f"line {self._i}: '{what}' needs {minimum} value(s), got {len(fields)}")
        return fields

    def integer(self, what: str, allowed=None) -> int:
        raw = self.next(what)[0]
        try:
            value = float(raw)
        except ValueError:
            raise TabError(f"line {self._i}: '{what}' must be a number, got '{raw}'") from None
        if value != int(value) or (allowed is not None and int(value) not in allowed):
            raise TabError(f"line {self._i}: '{what}' has the invalid value '{raw}'")
        return int(value)

    def floats(self, what: str, count: int) -> list[float]:
        raw = self.next(what, count)[:count]
        try:
            return [float(x) for x in raw]
        except ValueError:
            raise TabError(f"line {self._i}: '{what}' must hold numbers, got {raw}") from None


def loads(text: str) -> Design:
    r = _Records(text)
    angle = r.floats("segmentation angle", 1)[0]
    if not 0 < angle <= 20:
        raise TabError("the segmentation angle must be between 0 and 20 degrees")
    unit = r.next("model units")[0]
    if unit not in ("mm", "inches"):
        raise TabError(f"model units must be 'mm' or 'inches', got '{unit}'")
    s = 1.0 if unit == "mm" else INCH
    supplier = r.next("supplier")[0]
    core = r.next("core type")[0]
    counts = core_dim_count()
    if core not in counts:
        raise TabError(f"unknown core type '{core}'")
    dims = [v * s for v in r.floats("core dimensions", counts[core])]
    design = Design(core, dims, supplier, angle)
    design.gap_location = r.integer("air gap location", (0, 1, 2, 3))
    if design.gap_location:
        design.gap = r.floats("air gap", 1)[0] * s
    if not r.integer("winding status", (0, 1)):
        return design

    n_layers = r.integer("number of layers")
    if n_layers < 1:
        raise TabError("the number of layers must be positive")
    top, side, spacing, bobbin = (v * s for v in r.floats("margins", 4))
    draw_bobbin = bool(r.integer("bobbin status", (0, 1)))
    arrangement = {1: "topdown", 2: "concentric"}[r.integer("winding type", (1, 2))]
    conductor = r.integer("conductor type", (1, 2))
    layers = []
    for i in range(n_layers):
        a, b, c, d = r.floats(f"layer {i + 1}", 4)
        turns, segments = (c, None) if conductor == 1 else (b, d)
        if turns != int(turns) or turns < 1:
            raise TabError(f"layer {i + 1}: the number of turns must be a positive integer")
        if conductor == 1:
            layers.append(Layer(a * s, b * s, int(turns), d * s))
        else:
            if segments != int(segments) or segments < 6:
                raise TabError(f"layer {i + 1}: a round conductor needs at least 6 segments")
            layers.append(Layer(a * s, a * s, int(turns), c * s, int(segments)))
    design.winding = Winding(arrangement, layers, top, side, spacing, bobbin, draw_bobbin and bobbin > 0)
    if not r.integer("setup status", (0, 1)):
        return design

    core_mat, coil_mat = r.next("materials", 2)[:2]
    primary = [int(x) for x in r.next("primary layers")]
    secondary = [int(x) for x in r.next("secondary layers", 0)]
    if sorted(primary + secondary) != list(range(1, n_layers + 1)):
        raise TabError("each layer must be listed exactly once as primary or secondary")
    groups = []
    for _ in range(r.integer("number of winding groups")):
        name, *members = r.next("winding group", 2)
        members = [int(x) for x in members]
        branches = r.integer(f"parallel branches of {name}")
        groups.append(Group(name, members, branches))
    grouped = [n for g in groups for n in g.layers]
    if len(set(grouped)) != len(grouped) or not set(grouped) <= set(primary + secondary):
        raise TabError("a winding group repeats a layer or names one that does not exist")
    analysis = Analysis(core_mat, coil_mat, primary, secondary, groups)
    analysis.frequency = parse_frequency(r.next("adaptive frequency")[0])
    kind = r.integer("frequency sweep", (0, 1, 2))
    if kind:
        start, stop, count = r.next("sweep definition", 3)[:3]
        analysis.sweep = Sweep(
            {1: "linear", 2: "log"}[kind], parse_frequency(start), parse_frequency(stop), int(float(count))
        )
    passes, err = r.floats("solution setup", 2)
    analysis.max_passes, analysis.percent_error = int(passes), err
    design.analysis = analysis
    return design


def load(path) -> Design:
    return loads(Path(path).read_text(encoding="utf-8", errors="replace"))


def dumps(design: Design) -> str:
    """Write a design in the kit's format (always in mm)."""

    def g(v):
        return f"{v:.10g}"

    out = []

    def row(values, note):
        out.append("\t".join(str(v) for v in values) + f"\t\t\t%{note}")

    row([g(design.segment_angle)], "Segmentation Angle: should be between 0 to 20")
    row(["mm"], "Model Units: mm or inches")
    row([design.supplier or "Custom"], "Supplier Name")
    row([design.core_type], "Core Type")
    row([g(v) for v in design.dims], "CoreDimensions: " + ",".join(f"D{i + 1}" for i in range(len(design.dims))))
    row([design.gap_location], "Include Airgap: 0 to exclude, 1 for Airgap on central leg, 2 for Side leg, 3 for both")
    if design.gap_location:
        row([g(design.gap)], " Airgap Value")
    w = design.winding
    row([1 if w else 0], "Winding Status: 1 for Create Winding, 0 for exclude winding")
    if not w:
        return "\n".join(out) + "\n"
    row([len(w.layers)], "Number of Layers")
    row([g(w.top_margin), g(w.side_margin), g(w.layer_spacing), g(w.bobbin_thickness)],
        "Margin Dimensions (Top Margin, Side Margin, Layer Spacing, Bobbin Thickness)")
    row([int(w.draw_bobbin)], "Bobbin Status 0:Exclude bobbin from Geometry 1:Include Bobbin in Geometry")
    row([1 if w.arrangement == "topdown" else 2], "Winding Type 1:TopDown 2:Concentric")
    round_wire = w.layers[0].is_round
    row([2 if round_wire else 1], "Conductor Type 1:Rectangular 2:Circular")
    for i, l in enumerate(w.layers, 1):
        if round_wire:
            row([g(l.width), l.turns, g(l.insulation), l.segments],
                f"Layer {i} specifications :Conductor Diameter, Number of Turns, Insulation Thickness, Number of Segments")
        else:
            row([g(l.width), g(l.height), l.turns, g(l.insulation)],
                f"Layer {i} specifications :Conductor Width, Conductor Height, Number of Turns, Insulation Thickness")
    a = design.analysis
    row([1 if a else 0], "Setup Defined: 0 for No, 1 for Define setup")
    if not a:
        return "\n".join(out) + "\n"
    row([a.core_material, a.coil_material], " Core Material and Coil Material")
    row(a.primary, "Layers Defined as Primary")
    row(a.secondary, "Layers Defined as Secondary")
    row([len(a.groups)], "No. of Winding Groups Defined: 0 for no definition")
    for grp in a.groups:
        row([grp.name, *grp.layers], " Group Name followed by Layers in Group")
        row([grp.branches], " No. of Parallel branches in Group")
    row([format_frequency(a.frequency)], "Adaptive Frequency")
    row([{None: 0, "linear": 1, "log": 2}[a.sweep.scale if a.sweep else None]],
        "Frequency Sweep Defined: 0 for No Sweep, 1 for Linear Sweep, 2 for Logarithmic Sweep")
    if a.sweep:
        row([format_frequency(a.sweep.start), format_frequency(a.sweep.stop), a.sweep.count],
            "Sweep Definition: Start Frequency, Stop Frequency and Count/Samples")
    row([a.max_passes, g(a.percent_error)], "Solution Setup:Maximum No. of Passes and Percentage Error")
    return "\n".join(out) + "\n"


def dump(design: Design, path) -> None:
    Path(path).write_text(dumps(design), encoding="utf-8")
