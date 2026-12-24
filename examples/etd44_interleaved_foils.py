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
"""Define a transformer in Python instead of a .tab file.

ETD44 core, 0.5 mm centre gap, foil primary and foil secondary.
Usage: python examples/etd44_interleaved_foils.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from etk import Analysis, Design, Group, Layer, RunOptions, Winding, run  # noqa: E402
from etk.library import load_cores  # noqa: E402

foil = Layer(width=0.2, height=28.0, turns=1, insulation=0.05)
design = Design(
    core_type="ETD",
    dims=load_cores()["Ferroxcube"]["ETD"]["ETD44/22/15"],
    supplier="Ferroxcube",
    gap_location=1,  # centre leg
    gap=0.5,
    winding=Winding("concentric", [foil] * 6, top_margin=0.5, side_margin=0.5, layer_spacing=0.1, bobbin_thickness=1.0),
    analysis=Analysis("3C94", "copper", primary=[1, 2, 5, 6], secondary=[3, 4],
                      groups=[Group("primary", [1, 2, 5, 6]), Group("secondary", [3, 4])]),
)

if __name__ == "__main__":
    # Add "maxwell" to the solvers to run both and compare them.
    results = run(design, "etd44_out", solvers=["elmer"], options=RunOptions(frequencies=[100e3], max_passes=1))
    print("notes:", results["elmer"].notes or "none")
