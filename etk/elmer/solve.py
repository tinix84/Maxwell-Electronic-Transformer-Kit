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
"""Elmer backend: mesh, statics, frequency sweep, field files."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from .. import circuit, library, rules
from ..model import Design
from ..options import RunOptions
from ..report import Result
from . import case, cuts, loss, mesh as meshing, post, runner, windings
from .cores import SYMMETRY, polygon_sides
from .view3d import Viewer


@dataclass
class ElmerOptions:
    mesh: meshing.MeshOptions = field(default_factory=meshing.MeshOptions)
    max_tetrahedra: int = 150_000  # limit for a refined mesh
    primary_voltage: float | None = None  # V rms on the first group, for the core loss
    save_fields: bool = True  # 3-D view and .vtu files
    linear: str = "mumps"
    elmer: str | None = None


def skin_depth(sigma: float, f: float) -> float:
    """mm"""
    return 1e3 / math.sqrt(math.pi * f * post.MU0 * sigma)


def conductor_model(design: Design, freqs, sigma: float) -> tuple[list[float], list[float], dict]:
    """(frequencies with the conductors meshed, frequencies with a surface impedance, mesh settings).

    A mesh resolves conductors up to about 3 skin depths.  Beyond that the current
    flows in a thin layer and the impedance of the surface describes it well; for round
    wires, whose surface is curved, only from about 8 skin depths on.
    The limits come from validation/foil_in_closed_window.py.
    """
    layers = design.winding.layers
    thin, thick = (g(min(l.width, l.height) for l in layers) for g in (min, max))
    limit = 8.0 if layers[0].is_round else 3.0
    meshed = [f for f in freqs if thin < limit * skin_depth(sigma, f)]
    surface = [f for f in freqs if f not in meshed]
    settings: dict = {}
    if meshed:
        ratio = thick / skin_depth(sigma, max(meshed))
        if layers[0].is_round:
            if ratio > 1.5:
                settings["strip"] = 0.6 * skin_depth(sigma, max(meshed))
        elif ratio > 1.5:
            settings["sheets"] = 2 if ratio <= 2 else 3
    return meshed, surface, settings


def _notes(design: Design, o: ElmerOptions, meshed, surface, sigma) -> list[str]:
    notes = [f"winding does not fit the core: {p}" for p in rules.fit_problems(design)]
    layers = design.winding.layers
    if layers[0].is_round and not o.mesh.equal_area_wire:
        deficit = max(1 - windings.conductor_area(t) / (math.pi * t.width**2 / 4) for t in rules.layout(design))
        if deficit > 0.02:
            notes.append(f"the kit's polygonal wires have up to {100 * deficit:.0f} % less copper than round ones, so the "
                         "resistance is about as much too high (equal_area_wire corrects this)")
    if surface:
        notes.append(f"from {surface[0]:.4g} Hz the conductors are represented by their surface impedance")
    thick = max(min(l.width, l.height) for l in layers)
    if not o.mesh.strip:
        coarse = [f for f in meshed if thick > 2 * skin_depth(sigma, f)]
        if coarse:
            notes.append("the AC resistance is up to 10 % too high at " + ", ".join(f"{f:.4g} Hz" for f in coarse)
                         + ", where the conductors are 2 to 3 skin depths thick")
    return notes


def check(design: Design, common: RunOptions, options: ElmerOptions) -> None:
    """Raise what would stop the run later."""
    for program in ("ElmerGrid", "ElmerSolver"):
        runner.find(program, options.elmer)


def solve(design: Design, folder, common: RunOptions, options: ElmerOptions, log=print) -> Result:
    o = options
    a = design.analysis
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    material = library.load_core_material(a.core_material)
    sigma = library.coil_conductivity(a.coil_material)
    freqs = common.resolve_frequencies(design)
    meshed, surface, settings = conductor_model(design, freqs, sigma)
    if o.mesh.strip is None and o.mesh.sheets == 1:
        o = replace(o, mesh=replace(o.mesh, **settings))
    notes = _notes(design, o, meshed, surface, sigma)
    for n in notes:
        log(f"note: {n}")
    turns = rules.layout(design)
    groups = a.all_groups()
    parts = circuit.branches(design, turns, groups)
    names = [g.name for g in groups]

    # Statics, repeated on finer meshes until inductance and leakage settle.
    tolerance, limit = common.tolerance(design), common.passes(design)
    history, kept, previous = [], None, None
    for k in range(limit):
        try:
            info = meshing.build(design, folder / f"mesh_{k + 1}", replace(o.mesh, scale=o.mesh.scale * 0.8**k))
        except RuntimeError as e:
            if kept is None:
                raise
            notes.append(f"mesh refinement stopped before the tolerance was reached: {e}")
            log(f"note: {notes[-1]}")
            break
        if kept is not None and info.tetrahedra > o.max_tetrahedra:
            notes.append(f"mesh refinement stopped at {o.max_tetrahedra} tetrahedra before the tolerance was reached")
            log(f"note: {notes[-1]}")
            break
        runner.convert_mesh(info.msh, o.elmer)
        dc_dir = folder / f"dc_{k + 1}"
        case.write(info, dc_dir, material.mu(0), sigma, linear=o.linear)
        files = runner.solve(dc_dir, o.elmer)
        dc = post.static(files, info, material.mu(0), sigma)
        _remove(files)
        l = circuit.equal_sharing(dc.l, parts)
        monitor = {"L_" + names[0]: l[0, 0]}
        if len(names) > 1:
            monitor[f"leakage_{names[0]}_{names[1]}"] = circuit.pairs(names, l)[0].leakage
        change = None if previous is None else max(abs(monitor[q] / previous[q] - 1) for q in monitor)
        history.append({"pass": k + 1, "tetrahedra": info.tetrahedra, **monitor, "change": change})
        log(f"pass {k + 1}: {info.tetrahedra} tetrahedra, " + ", ".join(f"{q} = {v:.5g} H" for q, v in monitor.items())
            + ("" if change is None else f", change {100 * change:.2f} %"))
        if change is not None and change <= tolerance:
            break  # the coarser mesh is confirmed; keep it for the AC runs
        kept, previous = (info, dc), monitor
    else:
        if limit > 1:
            notes.append(f"the results still changed by {100 * change:.1f} % in the last mesh pass")
            log(f"note: {notes[-1]}")
    info, dc = kept

    matrices, losses, checks, split = [circuit.TurnMatrix(0.0, dc.r, dc.l)], [], {}, []
    inside = cuts.region(design) if len(parts) > 1 else None
    viewer = Viewer(design, info, names) if o.save_fields else None

    def keep(m: post.Solution, path) -> None:
        if inside:
            current = cuts.shorted(m, parts, len(turns))
            split.append(cuts.split(m, info, inside, current, material.mu(m.frequency), sigma))
            planes = cuts.mirror_planes(m, info, design, current)
            if o.save_fields and planes:
                cuts.save(folder / f"cuts_{m.frequency:.0f}Hz.npz", planes)
        if viewer:
            sets = _current_sets(m, parts, len(turns), names)
            viewer.add(m, sets)
            post.save_fields(m, info, sets, path)

    keep(dc, folder / "fields_dc.vtu")
    for f in freqs:
        sub = folder / f"ac_{f:.0f}Hz"
        case.write(info, sub, material.mu(f), sigma, f, linear=o.linear, skin=f in surface)
        files = runner.solve(sub, o.elmer)
        evaluate = post.harmonic_skin if f in surface else post.harmonic
        m = evaluate(files, info, material.mu(f), sigma, f, dc)
        _remove(files)
        checks[f"{f:g} Hz"] = m.check
        if m.check > (1e-4 if f in surface else 1e-6):
            raise runner.ElmerError(f"{f:g} Hz: two evaluations of the winding currents differ by {m.check:.1e}; "
                                    "the field solution is not usable")
        z = circuit.equal_sharing(m.z, parts)
        log(f"{f:g} Hz: " + ", ".join(f"L_{n} = {z[i, i].imag / (2 * math.pi * f):.5g} H, R_{n} = {z[i, i].real:.4g} ohm"
                                      for i, n in enumerate(names)))
        if o.primary_voltage and material.cm is not None:
            peak = np.zeros(len(names), complex)
            peak[0] = math.sqrt(2) * o.primary_voltage / z[0, 0]
            entry = loss.core_loss(m, info, material, circuit.turn_currents(parts, len(turns), peak))
            if entry["B_rms_volume_T"] > loss.LINEAR_LIMIT:
                entry["loss_W"] = None
                notes.append(f"{f:g} Hz: {o.primary_voltage:g} V would need {entry['B_rms_volume_T']:.2g} T in the core; "
                             "the ferrite saturates and the linear model does not apply, so no core loss is given")
                log(f"note: {notes[-1]}")
            losses.append({"frequency_Hz": f, "primary_V_rms": o.primary_voltage, **entry})
        keep(m, folder / f"fields_{f:.0f}Hz.vtu")
        matrices.append(circuit.TurnMatrix(f, m.r, m.l))
        del m
    if o.primary_voltage and material.cm is None:
        notes.append(f"no core loss: the kit has no loss data for {material.name}")
    details = {
        "model": {"symmetry": SYMMETRY[design.core_type], "sides_of_round_parts": polygon_sides(design.segment_angle),
                  "tetrahedra": info.tetrahedra, "worst_element_quality": info.worst_quality},
        "mesh_passes": history,
        "core_loss": losses,
        "current_check": checks,
        "inside_and_outside": split,
    }
    result = Result("elmer", design, [t.name for t in turns], names, parts, matrices, notes, details)
    if viewer:
        viewer.write(folder / "view3d.html", result)
        log(f"3-D view: {folder / 'view3d.html'}")
    return result


def _remove(files) -> None:
    for f in files:
        f.unlink()


def _current_sets(m, parts, n_turns, names) -> dict[str, np.ndarray]:
    """Turn currents for 1 A in the first group: others open, and second one shorted."""
    def unit(k):
        i = np.zeros(len(parts))
        i[k] = 1.0
        return i

    sets = {f"{names[0]} 1 A, others open": circuit.turn_currents(parts, n_turns, unit(0))}
    if len(parts) > 1:
        z = circuit.equal_sharing(m.z if m.frequency else m.l, parts)
        i = unit(0).astype(z.dtype)
        i[1] = -z[1, 0] / z[1, 1]
        sets[f"{names[0]} 1 A, {names[1]} shorted"] = circuit.turn_currents(parts, n_turns, i)
    return sets
