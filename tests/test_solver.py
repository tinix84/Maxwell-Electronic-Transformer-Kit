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
"""Tests that run Elmer.  They are skipped if Elmer is not installed."""

import sys
from pathlib import Path

import numpy as np
import pytest

from etk import circuit, RunOptions, run
from etk.elmer import runner
from etk.elmer.solve import ElmerOptions
from etk.report import terminal_table

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
import foil_in_closed_window as foil  # noqa: E402

try:
    runner.find("ElmerSolver")
    HAVE_ELMER = True
except runner.ElmerError:
    HAVE_ELMER = False
needs_elmer = pytest.mark.skipif(not HAVE_ELMER, reason="Elmer is not installed")


@pytest.fixture(scope="module")
def foil_result(tmp_path_factory):
    d = foil.design()
    results = run(d, tmp_path_factory.mktemp("foil"), options=RunOptions(frequencies=[100.0, 100e3], max_passes=1),
                  elmer=ElmerOptions(save_fields=False), log=lambda *_: None)
    return d, results["elmer"]


@needs_elmer
def test_foil_winding_against_theory(foil_result):
    d, r = foil_result
    for row in terminal_table(r):
        resistance, leakage = foil.theory(d, row["frequency_Hz"])
        assert row["Rsc_pri_sec_ohm"] == pytest.approx(resistance, rel=0.03)
        assert row["Lleak_pri_sec_H"] == pytest.approx(leakage, rel=0.03)


@needs_elmer
def test_low_frequency_limit_equals_statics(foil_result):
    _, r = foil_result
    dc, low, _ = r.matrices
    assert np.allclose(low.l, dc.l, rtol=1e-4)
    # The AC basis resolves the resistive current distribution better than the
    # static conduction solver does; the difference shrinks with the mesh.
    assert np.allclose(np.diag(low.r), np.diag(dc.r), rtol=0.015)


@needs_elmer
def test_the_two_current_evaluations_agree(foil_result):
    assert max(foil_result[1].details["current_check"].values()) < 1e-8


@needs_elmer
def test_the_parts_inside_and_outside_add_up(foil_result):
    _, r = foil_result
    for m, part in zip(r.matrices[1:], r.details["inside_and_outside"][1:]):
        short = circuit.short_circuit(circuit.equal_sharing(m.z, r.parts), 0, 1)
        assert sum(part["R_ohm"].values()) == pytest.approx(short.real, rel=0.01)
        assert sum(part["L_H"].values()) == pytest.approx(short.imag / (2 * np.pi * m.frequency), rel=0.01)
        assert part["R_ohm"]["outside the core"] == 0  # a closed pot core


@needs_elmer
def test_surface_impedance_against_theory(tmp_path):
    """Elmer 26.2 gives a wrong field for all turns but the first if this case is set up carelessly."""
    d = foil.design()
    r = run(d, tmp_path, options=RunOptions(frequencies=[1e6], max_passes=1), elmer=ElmerOptions(save_fields=False),
            log=lambda *_: None)["elmer"]
    assert any("surface impedance" in n for n in r.notes)
    part = r.details["inside_and_outside"][-1]
    assert sum(part["R_ohm"].values()) == pytest.approx(terminal_table(r)[-1]["Rsc_pri_sec_ohm"], rel=1e-3)
    assert sum(part["L_H"].values()) == pytest.approx(terminal_table(r)[-1]["Lleak_pri_sec_H"], rel=0.01)
    assert max(r.details["current_check"].values()) < 1e-6
    row = terminal_table(r)[-1]
    resistance, leakage = foil.theory(d, 1e6)
    assert row["Rsc_pri_sec_ohm"] == pytest.approx(resistance, rel=0.05)
    assert row["Lleak_pri_sec_H"] == pytest.approx(leakage, rel=0.05)


def test_silent_mumps_failure_is_detected(tmp_path, monkeypatch):
    """Elmer 26.2 prints the MUMPS error, returns a zero field and finishes normally."""
    def fake(folder, _):
        (Path(folder) / "elmersolver.log").write_text(
            " ** ERROR RETURN ** FROM ZMUMPS INFO(1)=  -13\nELMER SOLVER FINISHED AT: now\n")

    monkeypatch.setattr(runner.execute, "run_elmer_solver", fake)
    monkeypatch.setattr(runner, "find", lambda *_: "ElmerSolver")
    with pytest.raises(runner.ElmerError, match="out of memory"):
        runner.solve(tmp_path)


def test_an_explicit_elmer_folder_is_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("ELMER_HOME", "/opt/elmer")
    with pytest.raises(runner.ElmerError, match="not found in"):
        runner.find("ElmerSolver", tmp_path)
