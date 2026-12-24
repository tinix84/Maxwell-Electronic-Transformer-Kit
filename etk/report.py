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
"""Results in one form for both solvers, and their comparison."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from . import circuit, tabfile
from .model import Design


@dataclass
class Result:
    solver: str  # "elmer" or "maxwell"
    design: Design
    labels: list[str]  # rows of the matrices: turns, or winding groups
    groups: list[str]
    parts: list  # turn indices per group and branch
    matrices: list[circuit.TurnMatrix]  # by frequency; 0 Hz is the static solution
    notes: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)  # solver-specific entries of results.json


def terminal_table(r: Result) -> list[dict]:
    """One row per frequency with all terminal quantities (SI units)."""
    names, rows = r.groups, []
    parallel = any(len(p) > 1 for p in r.parts)
    for m in r.matrices:
        l, res = circuit.equal_sharing(m.l, r.parts), circuit.equal_sharing(m.r, r.parts)
        row = {"frequency_Hz": m.frequency}
        for i, n in enumerate(names):
            row[f"L_{n}_H"], row[f"R_{n}_ohm"] = l[i, i], res[i, i]
        w = 2 * math.pi * m.frequency
        for i, p in enumerate(circuit.pairs(names, l)):
            tag = f"{p.a}_{p.b}"
            ia, ib = names.index(p.a), names.index(p.b)
            row[f"M_{tag}_H"], row[f"k_{tag}"] = l[ia, ib], p.coupling
            row[f"Lleak_{tag}_H"] = p.leakage
            if m.frequency:
                z = circuit.short_circuit(circuit.equal_sharing(m.z, r.parts), ia, ib)
                row[f"Rsc_{tag}_ohm"] = z.real
                if parallel:
                    z = circuit.short_circuit(circuit.connected(m.z, r.parts), ia, ib)
                    row[f"Rsc_connected_{tag}_ohm"], row[f"Lsc_connected_{tag}_H"] = z.real, z.imag / w
            else:
                row[f"Rsc_{tag}_ohm"] = res[ia, ia] + p.ratio**2 * res[ib, ib]
        rows.append({k: float(v) for k, v in row.items()})
    return rows


def _write_table(rows: list[dict], path) -> None:
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(rows)


def write_reports(r: Result, folder) -> None:
    folder = Path(folder)
    rows = terminal_table(r)
    _write_table(rows, folder / "impedance.csv")
    labels = r.labels
    for m in r.matrices:
        tag = "dc" if m.frequency == 0 else f"{m.frequency:.0f}Hz"
        for kind, matrix in (("L", m.l), ("R", m.r)):
            with open(folder / f"turns_{kind}_{tag}.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["", *labels])
                w.writerows([n, *(f"{v:.9e}" for v in row)] for n, row in zip(labels, matrix))
    d = r.design
    summary = {
        "solver": r.solver,
        "core": {"type": d.core_type, "supplier": d.supplier, "dims_mm": d.dims, "gap_mm": d.gap,
                 "gap_location": d.gap_location, "material": d.analysis.core_material},
        "terminals": rows,
        **r.details,
        "notes": r.notes,
    }
    (folder / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if sum(m.frequency > 0 for m in r.matrices) > 1:
        plot([r], folder / "impedance.png")


def compare(results: list[Result], folder) -> list[dict]:
    """Tables of all solvers side by side, with differences to the first one."""
    folder = Path(folder)
    first, *others = [terminal_table(r) for r in results]
    out = []
    for base in first:
        f = base["frequency_Hz"]
        # Frequencies that went through text and units agree to a few digits only.
        same = [next((row for row in t if math.isclose(row["frequency_Hz"], f, rel_tol=1e-4)), None) for t in others]
        if None in same:
            continue
        for key, value in base.items():
            if key == "frequency_Hz" or any(key not in row for row in same):
                continue
            entry = {"frequency_Hz": f, "quantity": key, results[0].solver: value}
            for r, row in zip(results[1:], same):
                entry[r.solver] = row[key]
                entry[f"{r.solver}_vs_{results[0].solver}_percent"] = 100 * (row[key] / value - 1) if value else math.nan
            out.append(entry)
    _write_table(out, folder / "comparison.csv")
    if out:
        plot(results, folder / "comparison.png")
    return out


def plot(results: list[Result], path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = results[0].groups
    panels = [("R, ohm", [(n, f"R_{n}_ohm") for n in names]), ("L, H", [(n, f"L_{n}_H") for n in names])]
    if len(names) > 1:
        tag = f"{names[0]}_{names[1]}"
        panels[0][1].append((f"{names[0]}, {names[1]} shorted", f"Rsc_{tag}_ohm"))
        panels.append((f"leakage L referred to {names[0]}, H", [("leakage", f"Lleak_{tag}_H")]))
    fig, axes = plt.subplots(1, len(panels), figsize=(4.4 * len(panels), 3.4), layout="constrained")
    for ax, (title, curves) in zip(axes, panels):
        for r, line in zip(results, ("-", "--", ":")):
            rows = [row for row in terminal_table(r) if row["frequency_Hz"] > 0]
            for k, (label, key) in enumerate(curves):
                text = f"{label}, {r.solver}" if len(results) > 1 else label
                ax.plot([row["frequency_Hz"] for row in rows], [row[key] for row in rows], line,
                        marker="os^d"[k % 4], color=f"C{k}", ms=4, lw=1.5, label=text)
        ax.set(title=title, xlabel="frequency, Hz", xscale="log")
        if title.startswith("R"):
            ax.set_yscale("log")
        else:
            ax.set_ylim(0, 1.1 * ax.get_ylim()[1])
        ax.grid(alpha=0.3, which="both", lw=0.5)
        ax.legend(frameon=False, fontsize=8)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def save_design(design: Design, folder) -> None:
    tabfile.dump(design, Path(folder) / "design_parameters.tab")
