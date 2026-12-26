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
"""Elmer solver input, written with pyelmer.

One run excites the turns one after the other: "time step" k puts 1 V on the
start face of turn k and 0 V on every other electrode.  The system matrix does
not change between the steps, only the right-hand side does.

static:    div(sigma grad V) = 0 in the conductors, then
           curl(nu curl A) = -sigma grad V in the whole sector.
harmonic:  curl(nu curl A) + j w sigma A + sigma grad V = 0, with V and A
           solved together, so skin and proximity effects are included.
"""

from __future__ import annotations

import contextlib
import io
import math
import os
from pathlib import Path

from pyelmer import elmer

from .mesh import MeshInfo

FIELD_FILE = "fields"


def _linear(method: str, harmonic: bool) -> dict:
    """Direct solver keywords, including the edge basis and the gauge."""
    if method not in ("mumps", "umfpack"):
        raise ValueError("the linear solver must be 'mumps' or 'umfpack'")
    keys = {
        "Linear System Solver": "Direct",
        "Linear System Direct Method": method,
        "Linear System Refactorize": "Logical False",  # one factorisation for all turns
        "Mumps percentage increase working space": "Integer 40",
    }
    if harmonic:
        # Complete linear edge elements.  E = -j w A - grad V must be able to vary
        # linearly inside an element.  The default lowest-order basis cannot do that:
        # in thin conductors with elements longer than the skin depth it violates
        # Ampere's law badly while the result still looks plausible.
        keys["Second Kind Basis"] = "Logical True"
        # The tree gauge, Elmer's default for direct solvers, gave wrong inductances
        # for this problem (Elmer 26.2.1).  Without a gauge A is not unique, but B
        # and E are, and only those are used.  post.harmonic checks the result.
        keys["Use Tree Gauge"] = "Logical False"
    return keys


def write(mesh: MeshInfo, folder, mu_r: float, sigma: float, frequency: float = 0.0,
          linear: str = "mumps", skin: bool = False) -> Path:
    """Write case.sif for the magnetostatic (frequency 0) or harmonic problem.

    ``skin``: the conductors are not solved inside; an impedance condition on
    their surface stands for them.  It holds if they are several skin depths thick.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    harmonic = frequency > 0
    sim = elmer.Simulation()
    # ElmerGrid turns <mesh folder>/case.msh into <mesh folder>/case/mesh.*
    base = Path(os.path.relpath(mesh.msh.parent, folder)).as_posix()
    sim.header["Mesh DB"] = f'"{base}" "{mesh.msh.stem}"'
    sim.header["Results Directory"] = '"."'
    sim.settings = {
        "Max Output Level": 5,
        "Coordinate System": "Cartesian 3D",
        "Coordinate Scaling": "Real 1.0e-3",
        "Simulation Type": "Scanning",
        "Timestep Intervals": len(mesh.turns),
        "Timestep Sizes": "Real 1.0",
        "Output Intervals": 1,
        "Steady State Max Iterations": 1,
    }
    if harmonic:
        sim.settings["Angular Frequency"] = f"Real {2 * math.pi * frequency:.12e}"

    solvers = []
    if not harmonic:
        solvers.append(elmer.Solver(sim, "conduction", {
            "Equation": "Static Current Conduction",
            "Procedure": '"StatCurrentSolve" "StatCurrentSolver"',
            "Variable": "Potential",
            "Calculate Volume Current": "Logical False",
            "Linear System Solver": "Direct",
            "Linear System Direct Method": "umfpack",
        }))
    solvers.append(elmer.Solver(sim, "field", {
        "Equation": "MGDynamics",
        "Procedure": '"MagnetoDynamics" "%s"' % ("WhitneyAVHarmonicSolver" if harmonic else "WhitneyAVSolver"),
        "Variable": "AV[AV re:1 AV im:1]" if harmonic else "AV",
        "Nonlinear System Max Iterations": 1,
        **_linear(linear, harmonic),
        # With the impedance condition, Elmer 26.2.1 scales the imposed 1 V wrongly
        # when it reuses the factorised matrix: only the first turn comes out right.
        **({"Linear System Scaling": "Logical False"} if skin else {}),
    }))
    solvers.append(elmer.Solver(sim, "derived fields", {
        "Equation": "MGDynamicsCalc",
        "Procedure": '"MagnetoDynamics" "MagnetoDynamicsCalcFields"',
        "Potential Variable": 'String "AV"',
        **({"Angular Frequency": sim.settings["Angular Frequency"]} if harmonic else {}),
        "Calculate Current Density": f"Logical {not skin}",
        **({"Calculate Magnetic Vector Potential": "Logical True"} if skin else {}),
        "Calculate Nodal Fields": "Logical False",
        "Calculate Elemental Fields": "Logical True",
        **({} if harmonic else {"Impose Body Force Potential": "Logical True"}),
    }))
    output = elmer.Solver(sim, "output", {
        "Exec Solver": "After Timestep",
        "Equation": "ResultOutput",
        "Procedure": '"ResultOutputSolve" "ResultOutputSolver"',
        "Output File Name": FIELD_FILE,
        "Vtu Format": "Logical True",
        "Discontinuous Galerkin": "Logical True",
        "Average Within Materials": "Logical False",
        "Save Geometry Ids": "Logical True",
    })
    air_eq = elmer.Equation(sim, "air and core", [s for s in solvers if s.name != "conduction"] + [output])
    coil_eq = elmer.Equation(sim, "conductors", solvers + [output])

    air = elmer.Material(sim, "air", {"Relative Permeability": "Real 1.0"})
    core = elmer.Material(sim, "ferrite", {"Relative Permeability": f"Real {mu_r:.9g}"})
    metal = elmer.Material(sim, "conductor", {
        "Relative Permeability": "Real 1.0", "Electric Conductivity": f"Real {0 if skin else sigma:.9g}"})

    def body(name, number, material, equation, force=None):
        b = elmer.Body(sim, name, [number])
        b.material, b.equation, b.body_force = material, equation, force

    body("core", mesh.core, core, air_eq)
    body("air", mesh.air, air, air_eq)
    if mesh.bobbin:
        body("bobbin", mesh.bobbin, air, air_eq)
    source = None if harmonic else elmer.BodyForce(
        sim, "imposed potential", {"Electric Potential": 'Equals "Potential"'})
    for r in mesh.turns:
        body(r.turn.name, r.body, metal, None if skin else coil_eq, source)

    # Flux-parallel condition A x n = 0 on the outer boundary and mirror planes.
    flux_parallel = {"AV re {e}": "Real 0.0", "AV im {e}": "Real 0.0"} if harmonic else {"AV {e}": "Real 0.0"}
    elmer.Boundary(sim, "outer", [mesh.outer], dict(flux_parallel))
    for k, r in enumerate(mesh.turns, 1):
        # Elmer extrapolates the end segments of a table, so they must be flat.
        points = [(k - 2, 0), (k - 1, 0), (k, 1), (k + 1, 0), (k + 2, 0)]
        pulse = "Variable time\n    Real\n" + "".join(f"      {t} {v}.0\n" for t, v in points) + "    End"
        if harmonic:
            start = {"AV re": pulse, "AV im": "Real 0.0"}
            end = {"AV re": "Real 0.0", "AV im": "Real 0.0"}
        else:
            start = {"Potential": pulse, "AV": "Real 0.0"}
            end = {"Potential": "Real 0.0", "AV": "Real 0.0"}
        if skin:
            elmer.Boundary(sim, r.turn.name + "_surface", [r.surface], {
                "Layer Electric Conductivity": f"Real {sigma:.9g}", "Layer Relative Permeability": "Real 1.0"})
            elmer.Boundary(sim, r.turn.name + "_start", [r.start_edge], start)
            elmer.Boundary(sim, r.turn.name + "_end", [r.end_edge], end)
        else:
            elmer.Boundary(sim, r.turn.name + "_start", [r.start], {**flux_parallel, **start})
            elmer.Boundary(sim, r.turn.name + "_end", [r.end], {**flux_parallel, **end})
    with contextlib.redirect_stdout(io.StringIO()):  # pyelmer reports every file it writes
        sim.write_startinfo(str(folder))
        sim.write_sif(str(folder))
    return folder / sim.sif_filename
