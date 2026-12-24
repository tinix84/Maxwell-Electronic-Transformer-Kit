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
"""One analysis with Elmer, Maxwell or both, from the same design and settings."""

from __future__ import annotations

from pathlib import Path

from .model import Design
from .options import RunOptions
from .report import Result, compare, save_design, write_reports

SOLVERS = ("elmer", "maxwell")


def run(design: Design, folder, solvers=("elmer",), options: RunOptions | None = None,
        elmer=None, maxwell=None, log=print) -> dict[str, Result]:
    """Analyse ``design`` and write the results to ``folder``/<solver>.

    ``options`` applies to all solvers; ``elmer`` and ``maxwell`` take an
    ElmerOptions and a MaxwellOptions object for settings of one solver only.
    With both solvers, comparison.csv and comparison.png are written too.
    """
    unknown = set(solvers) - set(SOLVERS)
    if unknown or not solvers:
        raise ValueError(f"solver must be one of {', '.join(SOLVERS)}, or both")
    if design.winding is None or design.analysis is None:
        raise ValueError("the design needs a winding and an analysis setup")
    options = options or RunOptions()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    save_design(design, folder)
    backends = {}
    for name in solvers:
        # Imported here, so that one solver works without the packages of the other.
        if name == "elmer":
            from .elmer import solve as backend
            own = elmer or backend.ElmerOptions()
        else:
            from .maxwell import solve as backend
            own = maxwell or backend.MaxwellOptions()
        backend.check(design, options, own)  # all of them before the first long run
        backends[name] = backend, own
    results = {}
    for name, (module, own) in backends.items():
        prefix = f"[{name}] " if len(backends) > 1 else ""
        result = module.solve(design, folder / name, options, own, lambda text, p=prefix: log(p + text))
        if result is None:
            continue  # Maxwell project prepared, not solved
        write_reports(result, folder / name)
        results[name] = result
    if len(results) > 1:
        rows = compare(list(results.values()), folder)
        for row in rows:
            if row["quantity"].startswith(("L_", "Lleak", "Rsc_")) and "connected" not in row["quantity"]:
                difference = next(v for k, v in row.items() if k.endswith("_percent"))
                log(f"{row['frequency_Hz']:g} Hz {row['quantity']}: " + ", ".join(f"{n} {row[n]:.5g}" for n in results)
                    + f" ({difference:+.1f} %)")
    return results
