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
"""Compare the 2-D and the 3-D Elmer model for both demo transformers and variants of them.

Every case is solved with both models from DC to 10 MHz.  Three results are compared:

    3-D            complete geometry
    2-D            two sections: turns inside the core, and turns outside it
    window only    the section inside the core stands for the complete turn,
                   which is what a single 2-D drawing of a transformer assumes

Usage:
    python validation/compare_2d_3d.py run  <work folder> [case ...] [--solver elmer|elmer2d]
    python validation/compare_2d_3d.py mesh <work folder>      3-D mesh study with fewer turns
    python validation/compare_2d_3d.py plot <work folder>      field maps and docs/comparison/data
    python validation/compare_2d_3d.py plot                    curves only, from docs/comparison/data
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from etk import Design, Group, RunOptions, rules, run, tabfile  # noqa: E402
from etk.report import terminal_table  # noqa: E402

OUT = ROOT / "docs" / "comparison"
FREQUENCIES = [10e3, 100e3, 300e3, 1e6, 3e6, 10e6]
MAPS = [100e3, 10e6]
PLACES = ("inside the core", "outside the core")

INK, GREY, GRID = "#191919", "#666666", "#e4e4e4"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
MODELS = (("3-D", BLUE, "-", "o"), ("2-D, two sections", ORANGE, "-", "s"), ("2-D, window section only", AQUA, "--", "^"))


# --- cases ------------------------------------------------------------------


def _demo(name: str) -> Design:
    return tabfile.load(ROOT / "CoreUDM" / f"Demo_{name}.tab")


def _groups(d: Design, primary, secondary) -> Design:
    a = d.analysis
    a.primary, a.secondary = primary, secondary
    a.groups = [Group(a.groups[0].name, primary), Group(a.groups[1].name, secondary)]
    return d


def _half_depth() -> Design:
    d = _demo("Planar")
    d.dims[5] /= 2
    return d


CASES = {
    "planar": ("Planar, demo", lambda: _demo("Planar")),
    "planar_half_depth": ("Planar, core half as deep", _half_depth),
    "planar_interleaved": ("Planar, layers interleaved", lambda: _groups(_demo("Planar"), [1, 3, 5, 7], [2, 4, 6, 8])),
    "wire": ("Wire-wound, demo", lambda: _demo("WireWound")),
    "wire_two_to_one": ("Wire-wound, 18:9 turns, not interleaved", lambda: _groups(_demo("WireWound"), [1, 2], [3])),
}


def few_turns() -> Design:
    """The wire-wound demo with 3 instead of 9 turns per layer, for a fine 3-D mesh in little memory."""
    d = _demo("WireWound")
    pitch = rules.layout(d)[0].z - rules.layout(d)[1].z
    for layer in d.winding.layers:
        layer.turns = 3
    d.dims[4] -= 6 * pitch
    return d


def mesh_study(work: Path) -> None:
    from etk.elmer.mesh import MeshOptions
    from etk.elmer.solve import ElmerOptions

    options, rows = RunOptions(frequencies=[1e6, 10e6], max_passes=1), []
    for size in (None, 0.4):  # mm, elements at the wires
        own = ElmerOptions(mesh=MeshOptions(conductor_size=size), save_fields=False)
        r = run(few_turns(), work / f"few_turns_{size}", ("elmer",), options, elmer=own)["elmer"]
        rows.append({"elements": r.details["model"]["tetrahedra"], "terminals": terminal_table(r)})
    r = run(few_turns(), work / "few_turns_2d", ("elmer2d",), options)["elmer2d"]
    rows.append({"elements": None, "terminals": terminal_table(r)})
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    (OUT / "data" / "mesh_study.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


def outside_share(d: Design) -> float:
    """Part of the conductor length that has no core around it."""
    turns, win = rules.layout(d), rules.window(d)
    if win.leg == "round":
        from etk.elmer import cores

        return 1 - cores.round_core(d).share
    return 1 - 2 * win.leg_y * len(turns) / sum(rules.turn_length(d, t) for t in turns)


# --- results ----------------------------------------------------------------


def collect(work: Path) -> None:
    """Keep the numbers of the runs in the repository."""
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    for case in CASES:
        files = [work / case / s / "results.json" for s in ("elmer", "elmer2d")]
        if not all(f.exists() for f in files):
            continue
        data = {"title": CASES[case][0], "outside_share": outside_share(CASES[case][1]())}
        for key, f in zip(("3d", "2d"), files):
            r = json.loads(f.read_text(encoding="utf-8"))
            data[key] = {"model": r["model"], "terminals": r["terminals"], "inside_and_outside": r["inside_and_outside"]}
        (OUT / "data" / f"{case}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")


def quantities(data: dict) -> dict[str, dict[str, np.ndarray]]:
    """{model: {frequency, L, leakage, R, Rsc}} in Hz, H and ohm."""
    def table(rows, f):
        keys = list(rows[0])
        first = {"L": next(k for k in keys if k.startswith("L_")), "leakage": next(k for k in keys if k.startswith("Lleak")),
                 "R": next(k for k in keys if k.startswith("R_")), "Rsc": next(k for k in keys if k.startswith("Rsc_"))}
        return {"frequency": f, **{n: np.array([r[k] for r in rows]) for n, k in first.items()}}

    f3, f2 = (np.array([r["frequency_Hz"] for r in data[k]["terminals"]]) for k in ("3d", "2d"))
    return {MODELS[0][0]: table(data["3d"]["terminals"], f3), MODELS[1][0]: table(data["2d"]["terminals"], f2),
            MODELS[2][0]: table([s["window_section_only"] for s in data["2d"]["inside_and_outside"]], f2)}


def write_table(cases: dict[str, dict]) -> None:
    units = {"L": ("L_uH", 1e6), "leakage": ("leakage_nH", 1e9), "R": ("R_open_mohm", 1e3), "Rsc": ("R_shorted_mohm", 1e3)}
    with open(OUT / "comparison.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case", "frequency_Hz", "quantity", "3d", "2d", "2d_window_only", "2d_error_percent", "window_only_error_percent"])
        for case, data in cases.items():
            q = quantities(data)
            a, b, c = q.values()
            for i, freq in enumerate(a["frequency"]):
                k = int(np.argmin(abs(b["frequency"] - freq)))
                for name, (label, factor) in units.items():
                    x, y, z = a[name][i] * factor, b[name][k] * factor, c[name][k] * factor
                    row = [case, f"{freq:g}", label, f"{x:.5g}", f"{y:.5g}", f"{z:.5g}", f"{100 * (y / x - 1):.1f}",
                           f"{100 * (z / x - 1):.1f}"]
                    if name == "L":  # set by the core, not by the length of the turn
                        row[5] = row[7] = ""
                    w.writerow(row)


# --- pictures ---------------------------------------------------------------


def _style():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.size": 9, "text.color": INK, "axes.labelcolor": GREY, "axes.edgecolor": "#bbbbbb", "axes.titlesize": 10,
        "axes.titlelocation": "left", "axes.titlecolor": INK, "xtick.color": GREY, "ytick.color": GREY,
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.axisbelow": True, "legend.frameon": False, "savefig.dpi": 160, "figure.facecolor": "white"})
    return plt


def _save(fig, name: str) -> None:
    import matplotlib.pyplot as plt

    fig.savefig(OUT / name)
    plt.close(fig)
    print(OUT / name)


def _hz(f: float) -> str:
    return "DC" if f == 0 else f"{f / 1e6:g} MHz" if f >= 1e6 else f"{f / 1e3:g} kHz"


def curves(case: str, data: dict) -> None:
    plt = _style()
    fig, axes = plt.subplots(2, 2, figsize=(9, 6), layout="constrained", sharex=True)
    panels = (("L", "Inductance, secondary open", 1e6, "µH"), ("leakage", "Leakage inductance", 1e9, "nH"),
              ("R", "Resistance, secondary open", 1e3, "mΩ"), ("Rsc", "Resistance, secondary shorted", 1e3, "mΩ"))
    q = quantities(data)
    handles = []
    for ax, (key, title, factor, unit) in zip(axes.flat, panels):
        for name, color, line, marker in MODELS:
            if key == "L" and name == MODELS[2][0]:
                continue  # the flux path in the core, not the length of the turn, sets this inductance
            t = q[name]
            on = t["frequency"] > 0
            h, = ax.plot(t["frequency"][on], t[key][on] * factor, line, color=color, marker=marker, lw=2, ms=6,
                         markeredgecolor="white", markeredgewidth=1, label=name, zorder=3 if name == "3-D" else 2)
            if ax is axes.flat[1]:
                handles.append(h)
        ax.set(xscale="log", title=f"{title}, {unit}")
        if key.startswith("R"):
            ax.set_yscale("log")
            ax.yaxis.set_minor_formatter("")
        else:
            ax.set_ylim(0)
    for ax in axes[1]:
        ax.set_xlabel("frequency, Hz")
    fig.legend(handles=handles, loc="outside upper right", ncols=3)
    fig.suptitle(data["title"], x=0.01, ha="left", fontsize=12)
    _save(fig, f"{case}_curves.png")


def places(case: str, data: dict) -> None:
    """R and L with the secondary shorted, divided between the two places."""
    plt = _style()
    from matplotlib.patches import Patch

    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), layout="constrained")
    s3, s2 = data["3d"]["inside_and_outside"], data["2d"]["inside_and_outside"]
    freqs = [r["frequency_Hz"] for r in s3]
    for ax, key, title in ((axes[0], "R_ohm", "Resistance, secondary shorted"), (axes[1], "L_H", "Leakage inductance")):
        total = [sum(r[key].values()) for r in s3]
        for side, rows, color, light in ((-0.2, s3, BLUE, "#a8cbf3"), (0.2, s2, ORANGE, "#fbc7ac")):
            for i, f in enumerate(freqs):
                r = min(rows, key=lambda x: abs(x["frequency_Hz"] - f))[key]
                a, b = (100 * r[p] / total[i] for p in PLACES)
                ax.bar(i + side, a, 0.36, color=color)
                ax.bar(i + side, b, 0.36, bottom=a, color=light, edgecolor="white", linewidth=1.5)
        ax.set(xticks=range(len(freqs)), xticklabels=[_hz(f) for f in freqs], title=f"{title}, % of the 3-D value")
        ax.grid(axis="x", visible=False)
        ax.tick_params(axis="x", labelsize=8)
    names = (("3-D, inside the core", BLUE), ("3-D, outside", "#a8cbf3"), ("2-D, inside the core", ORANGE), ("2-D, outside", "#fbc7ac"))
    fig.legend(handles=[Patch(color=c, label=n) for n, c in names], loc="outside lower center", ncols=4)
    fig.suptitle(f"{data['title']}: {100 * data['outside_share']:.0f} % of the conductor length is outside the core",
                 x=0.01, ha="left", fontsize=12)
    _save(fig, f"{case}_inside_outside.png")


def maps(case: str, work: Path, f: float) -> None:
    """|B| on the two mirror planes, 2-D above 3-D, on one scale."""
    from etk.elmer import cuts
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import LogNorm

    plt = _style()
    design = CASES[case][1]()
    models = [("3-D", cuts.load(work / case / "elmer" / f"cuts_{f:.0f}Hz.npz")),
              ("2-D", cuts.load(work / case / "elmer2d" / f"cuts_{f:.0f}Hz.npz"))]
    turns = rules.layout(design)
    x1 = max(t.offset + t.width / 2 for t in turns) + 1
    z0, z1 = min(t.z - t.height / 2 for t in turns) - 0.8, max(t.z + t.height / 2 for t in turns) + 0.8
    flat = (x1 + 0.5) > 2 * (z1 - z0)
    window = models[1][1]["window"]
    top = 1e6 * np.percentile(window.b[window.kind != cuts.CORE], 99.5)
    norm = LogNorm(top / 100, top)
    size = (10, 4.2) if flat else (7, 8.6)
    fig, axes = plt.subplots(2, 2, figsize=size, layout="constrained", sharex=True, sharey=True)
    for row, (model, planes) in zip(axes, models):
        for ax, (name, place) in zip(row, (("window", PLACES[0]), ("end", PLACES[1]))):
            c = planes[name]
            near = ((c.points[..., 0] > -1.5) & (c.points[..., 0] < x1 + 1) & (abs(c.points[..., 1]) < z1 + 2)).any(axis=1)
            core = near & (c.kind == cuts.CORE)
            ax.add_collection(PolyCollection(c.points[core], facecolor="#d5d5d5", edgecolor="#d5d5d5", lw=0.3))
            rest = near & ~core
            p = PolyCollection(c.points[rest], array=np.maximum(1e6 * c.b[rest], top / 1000), cmap="Blues", norm=norm,
                               edgecolor="face", lw=0.2, rasterized=True)
            ax.add_collection(p)
            for t in turns:
                if t.segments is None:
                    xy = [(t.offset + a * t.width / 2, t.z + b * t.height / 2) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                else:
                    from etk.elmer.windings import _outline
                    xy = [(t.offset + r, t.z + z) for r, z in _outline(t, False)]
                ax.add_patch(plt.Polygon(xy, fill=False, ec=INK, lw=0.5))
            ax.set(xlim=(-0.5, x1), ylim=(z0, z1), title=f"{model}, {place}", aspect="auto" if flat else "equal")
            ax.grid(False)
        row[0].set_ylabel("z, mm")
    for ax in axes[1]:
        ax.set_xlabel("distance from the centre leg, mm")
    fig.colorbar(p, ax=list(axes.flat), label="|B|, µT per A in the primary", extend="both", shrink=0.8)
    fig.suptitle(f"{CASES[case][0]}, {_hz(f)}, secondary shorted", x=0.01, ha="left", fontsize=12)
    _save(fig, f"{case}_field_{_hz(f).replace(' ', '')}.png")


def top_view(cases) -> None:
    """Winding seen along the axis: which part of it has core on both sides."""
    import gmsh
    from etk.elmer import cores
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Patch

    plt = _style()
    fig, axes = plt.subplots(1, len(cases), figsize=(3.6 * len(cases), 3.8), layout="constrained")
    for ax, case in zip(np.atleast_1d(axes), cases):
        d = CASES[case][1]()
        win, turns = rules.window(d), rules.layout(d)
        gmsh.initialize(interruptible=False)
        gmsh.option.setNumber("General.Terminal", 0)
        occ, big = gmsh.model.occ, 3 * max(d.dims)
        plane = occ.addRectangle(-big, -big, 0.75 * win.z_max, 2 * big, 2 * big)
        occ.intersect([(2, plane)], cores.build(d))
        occ.synchronize()
        gmsh.model.mesh.generate(2)
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        index = {t: i for i, t in enumerate(tags)}
        nodes = gmsh.model.mesh.getElementsByType(2)[1]
        core = xyz.reshape(-1, 3)[[index[t] for t in nodes], :2].reshape(-1, 3, 2)
        gmsh.finalize()
        lo, hi = min(t.offset - t.width / 2 for t in turns), max(t.offset + t.width / 2 for t in turns)
        angle = np.linspace(0, math.pi / 2, 46)
        x, y = win.leg_x / 2, win.leg_y / 2
        if win.leg == "round":
            limit = cores.round_core(d).share * math.pi / 2
            line = [((x + r) * np.stack([np.cos(angle), np.sin(angle)], 1)) for r in (lo, hi)]
            inside = angle[:-1] + angle[1] / 2 < limit
        else:
            line = [np.concatenate([[(x + r, 0)], np.stack([x + r * np.cos(angle), y + r * np.sin(angle)], 1), [(0, y + r)]])
                    for r in (lo, hi)]
            inside = np.arange(len(line[0]) - 1) == 0
        quads = np.stack([line[0][:-1], line[0][1:], line[1][1:], line[1][:-1]], axis=1)
        for sx in (1, -1):
            for sy in (1, -1):
                colors = np.where(inside, BLUE, ORANGE)
                ax.add_collection(PolyCollection(quads * [sx, sy], facecolor=colors, edgecolor=colors, lw=0.3))
        ax.add_collection(PolyCollection(core, facecolor="#8f8f8f", edgecolor="#8f8f8f", lw=0.3))
        r = 16 if win.leg == "round" else 50
        ax.set(xlim=(-r, r), ylim=(-r, r), aspect="equal", xlabel="mm",
               title=f"{CASES[case][0].replace(', demo', '')}\n{100 * outside_share(d):.0f} % of the conductor outside")
        ax.grid(False)
    fig.legend(handles=[Patch(color="#8f8f8f", label="core legs"), Patch(color=BLUE, label="winding inside the core"),
                        Patch(color=ORANGE, label="winding outside")], loc="outside lower center", ncols=3)
    _save(fig, "top_view.png")


def summary(cases: dict[str, dict]) -> None:
    """Difference to 3-D of both 2-D results, for all cases."""
    plt = _style()
    fig, axes = plt.subplots(2, len(cases), figsize=(2.7 * len(cases), 5.4), layout="constrained", sharex=True, sharey="row", squeeze=False)
    for column, (case, data) in zip(axes.T, cases.items()):
        q = quantities(data)
        base = q["3-D"]
        for ax, key in zip(column, ("leakage", "Rsc")):
            ax.axhline(0, color=BLUE, lw=1.5)
            for name, color, line, marker in MODELS[1:]:
                k = [int(np.argmin(abs(q[name]["frequency"] - f))) for f in base["frequency"]]
                on = base["frequency"] > 0
                ax.plot(base["frequency"][on], (100 * (q[name][key][k] / base[key] - 1))[on], line, color=color, marker=marker,
                        lw=2, ms=6, markeredgecolor="white", markeredgewidth=1, label=name)
            ax.set_xscale("log")
        column[0].set_title(data["title"].replace(", ", ",\n", 1))
        column[1].set_xlabel("frequency, Hz")
    axes[0, 0].set_ylabel("leakage, difference in %")
    axes[1, 0].set_ylabel("R shorted, difference in %")
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="outside lower center", ncols=2)
    fig.suptitle("Difference of the 2-D results from 3-D (blue line)", x=0.01, ha="left", fontsize=12)
    _save(fig, "difference.png")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("run", "mesh", "plot"))
    p.add_argument("work", nargs="?", type=Path)
    p.add_argument("cases", nargs="*", default=[])
    p.add_argument("--solver", choices=("elmer", "elmer2d"), help="only one of the two models")
    a = p.parse_args()
    if unknown := set(a.cases) - set(CASES):
        p.error(f"unknown case {', '.join(unknown)}; there are {', '.join(CASES)}")
    if a.action != "plot" and not a.work:
        p.error(f"{a.action} needs a work folder")
    if a.action == "mesh":
        return mesh_study(a.work)
    if a.action == "run":
        for case in a.cases or CASES:
            run(CASES[case][1](), a.work / case, (a.solver,) if a.solver else ("elmer", "elmer2d"),
                RunOptions(frequencies=FREQUENCIES, max_passes=1), log=lambda text, c=case: print(c, text, flush=True))
        return
    OUT.mkdir(parents=True, exist_ok=True)
    if a.work:
        collect(a.work)
    cases = {c: json.loads(f.read_text(encoding="utf-8")) for c in CASES if (f := OUT / "data" / f"{c}.json").exists()}
    write_table(cases)
    for case, data in cases.items():
        curves(case, data)
        places(case, data)
        for f in MAPS if a.work else ():
            maps(case, a.work, f)
    summary(cases)
    top_view(["planar", "planar_half_depth", "wire"])


if __name__ == "__main__":
    main()
