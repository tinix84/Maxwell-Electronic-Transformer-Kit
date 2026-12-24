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
"""Run settings that apply to both solvers."""

from __future__ import annotations

from dataclasses import dataclass

from .model import Design


@dataclass
class RunOptions:
    """``None`` takes the value from the design (.tab) file."""

    frequencies: list[float] | None = None  # Hz; []: statics only (Elmer)
    max_passes: int | None = None  # mesh refinement passes
    percent_error: float | None = None  # their tolerance

    def passes(self, design: Design) -> int:
        return max(design.analysis.max_passes if self.max_passes is None else self.max_passes, 1)

    def tolerance(self, design: Design) -> float:
        """As a fraction."""
        return (design.analysis.percent_error if self.percent_error is None else self.percent_error) / 100

    def resolve_frequencies(self, design: Design) -> list[float]:
        if self.frequencies is not None:
            return sorted(set(self.frequencies))
        a = design.analysis
        return sorted({a.frequency, *(a.sweep.frequencies() if a.sweep else [])})
