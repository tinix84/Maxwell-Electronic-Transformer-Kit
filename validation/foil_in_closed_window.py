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
"""Compare the Elmer model with one-dimensional theory (Dowell).

An EQ core whose block is wider than its round window encloses the winding
completely.  With foils of almost the full window height the field is axial and
depends on the radius only, so theory is nearly exact.

Usage: python validation/foil_in_closed_window.py [output folder]
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from etk import Analysis, Design, Group, Layer, RunOptions, Winding, run, rules  # noqa: E402
from etk.elmer.solve import ElmerOptions, skin_depth  # noqa: E402
from etk.report import terminal_table  # noqa: E402

MU0, SIGMA = 4e-7 * math.pi, 5.8e7
WINDOW = 20.0  # mm


def design() -> Design:
    foil = Layer(width=0.3, height=19.7, turns=1, insulation=0.1)
    w = Winding("concentric", [foil] * 8, top_margin=0.05, side_margin=0.4, layer_spacing=0.2)
    a = Analysis("3C90", "copper", [1, 2, 3, 4], [5, 6, 7, 8],
                 [Group("pri", [1, 2, 3, 4]), Group("sec", [5, 6, 7, 8])])
    return Design("EQ", [40, 30, 12, 14, WINDOW / 2, 40], winding=w, analysis=a)


def theory(d: Design, f: float):
    """(R_pri + R_sec, leakage) for ampere-turns balanced at 1 A."""
    turns = rules.layout(d)
    chord = 24 / math.pi * math.sin(math.pi / 24)  # the model's circles are 24-sided
    h = d.winding.layers[0].width
    r0 = d.d(3) / 2
    # Field amplitude per ampere on the inner and outer side of each foil.
    amp = [min(k, 8 - k) for k in range(9)]
    loss = energy = 0.0
    for k, t in enumerate(turns):
        r = (r0 + t.offset) * 1e-3
        length = 2 * math.pi * r * chord
        area = length * WINDOW * 1e-3
        h1, h2 = amp[k] / (WINDOW * 1e-3), amp[k + 1] / (WINDOW * 1e-3)
        if k < 7:  # gap to the next foil
            nxt = r0 + turns[k + 1].offset
            gap = nxt - h / 2 - (r0 + t.offset + h / 2)
            rg = (r0 + t.offset + h / 2 + gap / 2) * 1e-3
            energy += 0.5 * MU0 * h2**2 * 2 * math.pi * rg * chord * gap * WINDOW * 1e-6
        if f == 0:
            loss += 0.5 * length / (SIGMA * h * 1e-3 * t.height * 1e-3)
            energy += 0.5 * MU0 * area * h * 1e-3 * (h1**2 + h1 * h2 + h2**2) / 3
        else:
            delta = skin_depth(SIGMA, f) * 1e-3
            g = (1 + 1j) / delta
            x = g * h * 1e-3
            import cmath
            # Complex Poynting vector into both faces of a foil with surface fields h1, h2.
            coth, csch = cmath.cosh(x) / cmath.sinh(x), 1 / cmath.sinh(x)
            s = 0.5 * g / SIGMA * ((h1**2 + h2**2) * coth - 2 * h1 * h2 * csch) * area
            loss += s.real
            energy += s.imag / (2 * math.pi * f)  # peak magnetic energy inside the foil
    return 2 * loss, 2 * energy


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "etk_validation")
    d = design()
    freqs = [20e3, 100e3, 300e3, 1e6, 3e6, 10e6]
    result = run(d, out, options=RunOptions(frequencies=freqs), elmer=ElmerOptions(save_fields=False))["elmer"]
    rows = terminal_table(result)
    print(f"\n{'frequency':>10} {'R model':>10} {'R theory':>10} {'diff':>7} {'Llk model':>10} {'Llk theory':>10} {'diff':>7}")
    for row in rows:
        r, l = theory(d, row["frequency_Hz"])
        rm, lm = row["Rsc_pri_sec_ohm"], row["Lleak_pri_sec_H"]
        print(f"{row['frequency_Hz']:10.0f} {rm * 1e3:8.4f}mR {r * 1e3:8.4f}mR {100 * (rm / r - 1):6.1f}% "
              f"{lm * 1e9:8.3f}nH {l * 1e9:8.3f}nH {100 * (lm / l - 1):6.1f}%")


if __name__ == "__main__":
    main()
