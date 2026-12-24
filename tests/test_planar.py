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
"""The 2-D model: mesh, and results against one-dimensional theory (Dowell)."""

import cmath
import math

import gmsh
import numpy as np
import pytest

from etk import RunOptions, circuit, library, rules, run, tabfile
from etk.elmer import planar, runner
from etk.elmer.solve import conductor_model, skin_depth
from etk.model import Analysis, Design, Group, Layer, Winding

try:
    runner.find("ElmerSolver")
    HAVE_ELMER = True
except runner.ElmerError:
    HAVE_ELMER = False
needs_elmer = pytest.mark.skipif(not HAVE_ELMER, reason="Elmer is not installed")
SIGMA = 5.8e7


def full_width() -> Design:
    """Four layers per winding that fill the window from wall to wall: the field is one-dimensional."""
    layer = Layer(20.0, 0.25, 1, 0.05)
    w = Winding("topdown", [layer] * 8, top_margin=0.2, side_margin=0.0, layer_spacing=0.1)
    w.side_margin = -layer.insulation  # copper touches the walls, which do not conduct
    a = Analysis("3C90", "copper", [1, 2, 3, 4], [5, 6, 7, 8],
                 [Group("pri", [1, 2, 3, 4]), Group("sec", [5, 6, 7, 8])])
    return Design("E", [60, 50, 10, 8, 2.4, 50, 0, 0], winding=w, analysis=a)


def dowell(d: Design, f: float):
    """(R, leakage) of the part inside the core, for ampere-turns balanced at 1 A."""
    mu0, turns = 4e-7 * math.pi, rules.layout(d)
    width, area = 20e-3, 20e-3 * 2 * d.d(6) * 1e-3
    h = turns[0].height * 1e-3
    g = (1 + 1j) / (skin_depth(SIGMA, f) * 1e-3)
    power = energy = 0.0
    for k in range(8):
        h1, h2 = min(k, 8 - k) / width, min(k + 1, 7 - k) / width
        s = 0.5 * g / SIGMA * ((h1**2 + h2**2) / cmath.tanh(g * h) - 2 * h1 * h2 / cmath.sinh(g * h)) * area
        power, energy = power + s.real, energy + s.imag / (2 * math.pi * f)
        if k < 7:
            gap = abs(turns[k].z - turns[k + 1].z) * 1e-3 - h
            energy += 0.5 * mu0 * h2**2 * area * gap
    return 2 * power, 2 * energy


@needs_elmer
@pytest.mark.parametrize("f", [1e5, 1e6, 1e7])
def test_window_section_against_theory(f, tmp_path):
    d = full_width()
    s = planar.build(d, "window", tmp_path, skin_depth(SIGMA, f) / 4)
    runner.convert_mesh(s.folder / "case.msh")
    ideal = library.CoreMaterial("ideal", np.array([0.0]), np.array([1e5]))  # theory assumes no field in the core
    r = next(planar.solve_section(s, [f], ideal, SIGMA))
    z = circuit.equal_sharing(r.z, circuit.branches(d, rules.layout(d), d.analysis.groups))
    short = circuit.short_circuit(z, 0, 1)
    resistance, leakage = dowell(d, f)
    print(f, short.real / resistance - 1, short.imag / (2 * math.pi * f) / leakage - 1, r.check)
    assert short.real == pytest.approx(resistance, rel=0.01)
    assert short.imag / (2 * math.pi * f) == pytest.approx(leakage, rel=0.01)
    assert r.check < 1e-8


@needs_elmer
def test_ring_section_dc_resistance(tmp_path):
    """A ring of rectangular cross-section: 1 / R = sigma h ln(r2 / r1) / (2 pi)."""
    d = tabfile.load(library.data_dir() / "Demo_Planar.tab")
    s = planar.build(d, "end", tmp_path, 0.03)
    runner.convert_mesh(s.folder / "case.msh")
    r = next(planar.solve_section(s, [0.0], library.load_core_material("3C15"), SIGMA))
    for k, t in enumerate(rules.layout(d)):
        axis = d.d(3) / math.pi
        r1, r2 = axis + t.offset - t.width / 2, axis + t.offset + t.width / 2
        assert r.r[k, k] == pytest.approx(2 * math.pi / (SIGMA * t.height * 1e-3 * math.log(r2 / r1)), rel=1e-3)


@pytest.mark.parametrize("section", planar.SECTIONS)
@pytest.mark.parametrize("first", [0.03, 0.0052, 0.003])
def test_conductors_are_meshed_with_rectangles(section, first, tmp_path):
    d = tabfile.load(library.data_dir() / "Demo_Planar.tab")
    s = planar.build(d, section, tmp_path, first)
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(tmp_path / "case.msh"))
        for b in s.bodies:
            for e in gmsh.model.getEntitiesForPhysicalGroup(2, b):
                assert list(gmsh.model.mesh.getElements(2, e)[0]) == [10]
    finally:
        gmsh.finalize()


def test_round_wires_are_refused(tmp_path):
    with pytest.raises(ValueError, match="E and EI cores"):
        run(tabfile.load(library.data_dir() / "Demo_WireWound.tab"), tmp_path, ["elmer2d"], RunOptions())


def test_the_conductor_model_follows_the_skin_depth():
    d = tabfile.load(library.data_dir() / "Demo_Planar.tab")  # 0.25 mm copper
    meshed, surface, settings = conductor_model(d, [1e3, 1e5, 3e5, 1e6, 1e7], SIGMA)
    assert (meshed, surface, settings) == ([1e3, 1e5, 3e5], [1e6, 1e7], {"sheets": 3})
    assert conductor_model(d, [1e3, 1e5], SIGMA)[2] == {}
    round_wire = tabfile.load(library.data_dir() / "Demo_WireWound.tab")  # 1 mm wire
    meshed, surface, settings = conductor_model(round_wire, [1e5, 1e6], SIGMA)
    assert (meshed, surface) == ([1e5], [1e6]) and settings["strip"] == pytest.approx(0.125, rel=0.01)
    assert np.isclose(skin_depth(SIGMA, 1e7), 0.0209, rtol=0.01)
